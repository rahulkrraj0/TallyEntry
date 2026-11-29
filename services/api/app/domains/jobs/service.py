import logging
import uuid
from datetime import date, datetime, time, timedelta, timezone
from typing import Any

from fastapi import HTTPException
from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.database import SessionLocal
from app.core.security import CurrentUser
from app.domains.jobs.models import SyncJob
from app.websocket.dispatcher import (
    ConnectorCommandFailed,
    adapter,
    build_command,
    execute_connector_command,
)
from app.websocket.manager import CommandUncertain, ConnectorOffline

logger = logging.getLogger("tallyentry.jobs")

# A job in one of these states can still change. SUCCEEDED and FAILED are final: an event or a late
# reply can never move a job out of them (so duplicate / out-of-order events are harmless).
OPEN_STATES = ("QUEUED", "SENT", "ACCEPTED", "UNCERTAIN")
IN_FLIGHT_STATES = ("QUEUED", "SENT", "ACCEPTED")
MAX_ERROR_CHARS = 1000


def _now() -> datetime:
    return datetime.now(timezone.utc)


async def _transition(
    session: AsyncSession,
    job_id: uuid.UUID,
    *,
    to: str,
    allowed_from: tuple[str, ...],
    result: dict[str, Any] | None = None,
    error: str | None = None,
    connector_id: uuid.UUID | None = None,
) -> bool:
    """Atomically move a job to `to` only if it is currently in `allowed_from`.

    A single conditional UPDATE, so two writers (the request that is waiting for the reply and the Bridge's
    asynchronous event) can never overwrite each other's final state. Returns True if this call changed the row.
    """
    values: dict[str, Any] = {"status": to, "updated_at": _now(), "error": (error or None) and error[:MAX_ERROR_CHARS]}
    if result is not None:
        values["result_payload"] = result
    if to in ("SUCCEEDED", "FAILED"):
        values["finished_at"] = _now()
    stmt = update(SyncJob).where(SyncJob.id == job_id, SyncJob.status.in_(allowed_from))
    if connector_id is not None:
        stmt = stmt.where(SyncJob.connector_id == connector_id)
    res = await session.execute(stmt.values(**values))
    await session.commit()
    return (res.rowcount or 0) > 0


async def create_command_job(
    session: AsyncSession,
    *,
    user: CurrentUser,
    connector_id: uuid.UUID,
    company_id: uuid.UUID | None,
    action: str,
    payload: dict[str, Any],
) -> SyncJob:
    """Validate the command against the Bridge's capabilities, then persist it as QUEUED (nothing is sent yet).

    Raises ActionNotSupported / PayloadNotSupported (before anything is stored) if the Bridge cannot do it.
    """
    adapter.validate(action, payload)
    job_id = uuid.uuid4()
    command = build_command(str(connector_id), str(company_id or ""), action, payload, job_id=str(job_id))
    job = SyncJob(
        id=job_id,
        organization_id=uuid.UUID(user.organization_id),
        company_id=company_id,
        connector_id=connector_id,
        created_by=user.user_id,
        action=action,
        correlation_id=command["correlation_id"],
        status="QUEUED",
        request_payload=payload,
    )
    session.add(job)
    await session.commit()
    return job


async def dispatch_job(session: AsyncSession, job: SyncJob) -> SyncJob:
    """Send a QUEUED job to its connector and record the outcome.

    The job is committed as SENT BEFORE the command goes out, so a crash mid-flight leaves a SENT row that
    startup recovery turns into UNCERTAIN (never a silent gap, never a false FAILED).

    The job id is the Bridge's idempotency key: if the same job is ever delivered twice, the Bridge returns
    the stored outcome and never posts twice.
    """
    if not await _transition(session, job.id, to="SENT", allowed_from=("QUEUED",)):
        await session.refresh(job)
        return job  # someone else already dispatched it

    command = build_command(
        str(job.connector_id), str(job.company_id or ""), job.action, job.request_payload, job_id=str(job.id)
    )
    command["correlation_id"] = job.correlation_id
    try:
        response = await execute_connector_command(
            str(job.connector_id),
            str(job.company_id or ""),
            job.action,
            job.request_payload,
            command=command,
            timeout=get_settings().write_command_timeout_seconds,
        )
        await _transition(session, job.id, to="SUCCEEDED", allowed_from=OPEN_STATES, result=response.get("payload") or {})
    except ConnectorCommandFailed as exc:
        await _transition(session, job.id, to="FAILED", allowed_from=OPEN_STATES, error=f"{exc.code}: {exc.message}")
    except ConnectorOffline as exc:
        # Nothing was sent, so this is a definitive failure.
        await _transition(session, job.id, to="FAILED", allowed_from=OPEN_STATES, error=str(exc))
    except CommandUncertain as exc:
        # May have been applied in Tally. Never FAILED; the Bridge reconciles and reports back via job.event.
        await _transition(session, job.id, to="UNCERTAIN", allowed_from=IN_FLIGHT_STATES, error=exc.reason)

    await session.refresh(job)  # an asynchronous Bridge event may already have advanced it
    return job


async def run_command_job(
    session: AsyncSession,
    *,
    user: CurrentUser,
    connector_id: uuid.UUID,
    company_id: uuid.UUID | None,
    action: str,
    payload: dict[str, Any],
) -> SyncJob:
    """Persist a job, send it to the connector, wait for the reply and record the outcome (in-request)."""
    job = await create_command_job(
        session, user=user, connector_id=connector_id, company_id=company_id, action=action, payload=payload
    )
    return await dispatch_job(session, job)


async def apply_connector_event(
    session: AsyncSession, connector_id: uuid.UUID, job_id: str, payload: dict[str, Any]
) -> bool:
    """Apply a Bridge job event to the SyncJob it names. Idempotent and monotonic. Returns True if the row changed.

    This is how UNCERTAIN jobs get resolved: after a timeout or reconnect the Bridge reconciles against Tally
    itself (it never resends) and reports the proven outcome here.

    The event must name a job that belongs to the connector that sent it; anything else is ignored.
    """
    try:
        jid = uuid.UUID(job_id)
    except ValueError:
        logger.warning("job event with a non-UUID job id ignored")
        return False

    event = payload.get("event")
    code = payload.get("error_code")
    message = payload.get("error_message")
    detail = f"{code}: {message}" if code and message else (code or message)

    if event == "job.completed":
        result = {"voucher_id": payload.get("voucher_id"), "reconciled": bool(payload.get("reconciled"))}
        return await _transition(
            session, jid, to="SUCCEEDED", allowed_from=OPEN_STATES, result=result, connector_id=connector_id
        )
    if event == "job.failed":
        return await _transition(
            session, jid, to="FAILED", allowed_from=OPEN_STATES, error=detail or "Failed", connector_id=connector_id
        )
    if event == "job.uncertain":
        state = str(payload.get("status") or "uncertain")
        text = f"[{state}] {detail}" if detail else f"[{state}]"
        return await _transition(
            session, jid, to="UNCERTAIN", allowed_from=IN_FLIGHT_STATES + ("UNCERTAIN",), error=text, connector_id=connector_id
        )
    if event == "job.accepted":
        return await _transition(session, jid, to="ACCEPTED", allowed_from=("SENT",), connector_id=connector_id)
    return False


async def recover_after_restart() -> dict[str, int]:
    """Run once at startup (single-process deployment).

    - QUEUED: the command was never sent, so it can be failed definitively.
    - SENT / ACCEPTED: the process died while the command was in flight, so the outcome is unknown ->
      UNCERTAIN. The Bridge may still report the true result (job.event) when it reconnects.
    """
    counts = {"queued_failed": 0, "in_flight_uncertain": 0}
    async with SessionLocal() as session:
        for status, new, msg, key in (
            ("QUEUED", "FAILED", "API restarted before the command was sent; nothing was applied in Tally.", "queued_failed"),
            ("SENT", "UNCERTAIN", "API restarted while the command was in flight; outcome unknown.", "in_flight_uncertain"),
            ("ACCEPTED", "UNCERTAIN", "API restarted while the command was in flight; outcome unknown.", "in_flight_uncertain"),
        ):
            rows = (await session.execute(select(SyncJob.id).where(SyncJob.status == status))).scalars().all()
            for job_id in rows:
                if await _transition(session, job_id, to=new, allowed_from=(status,), error=msg):
                    counts[key] += 1
    if any(counts.values()):
        logger.warning("startup recovery: %s", counts)
    return counts


async def get_job(session: AsyncSession, organization_id: uuid.UUID, job_id: uuid.UUID) -> SyncJob | None:
    job = await session.get(SyncJob, job_id)
    if job is None or job.organization_id != organization_id:
        return None
    return job


async def list_jobs(
    session: AsyncSession,
    organization_id: uuid.UUID,
    *,
    status: str | None = None,
    action: str | None = None,
    from_date: date | None = None,
    to_date: date | None = None,
    limit: int = 50,
    offset: int = 0,
) -> list[SyncJob]:
    if from_date and to_date and from_date > to_date:
        raise HTTPException(422, "'from' must not be after 'to'")
    query = (
        select(SyncJob)
        .where(SyncJob.organization_id == organization_id)
        .order_by(SyncJob.created_at.desc())
    )
    if status:
        query = query.where(SyncJob.status == status.upper())
    if action:
        query = query.where(SyncJob.action.ilike(f"%{action}%"))
    if from_date:
        query = query.where(SyncJob.created_at >= datetime.combine(from_date, time.min, tzinfo=timezone.utc))
    if to_date:
        query = query.where(SyncJob.created_at < datetime.combine(to_date + timedelta(days=1), time.min, tzinfo=timezone.utc))
    query = query.offset(offset).limit(limit)
    result = await session.execute(query)
    return list(result.scalars())


async def cancel_queued_job(session: AsyncSession, organization_id: uuid.UUID, job_id: uuid.UUID) -> None:
    job = await get_job(session, organization_id, job_id)
    if job is None:
        raise HTTPException(404, "Job not found")
    result = await session.execute(
        delete(SyncJob).where(
            SyncJob.id == job_id,
            SyncJob.organization_id == organization_id,
            SyncJob.status == "QUEUED",
        )
    )
    await session.commit()
    if not result.rowcount:
        raise HTTPException(409, "Only queued jobs that have not been dispatched can be cancelled")


async def retry_job(session: AsyncSession, organization_id: uuid.UUID, job_id: uuid.UUID) -> SyncJob:
    job = await get_job(session, organization_id, job_id)
    if job is None:
        raise HTTPException(404, "Job not found")
    if job.status != "FAILED":
        raise HTTPException(400, f"Cannot retry job in status {job.status}")

    command = build_command(
        str(job.connector_id),
        str(job.company_id or ""),
        job.action,
        job.payload,
        job_id=str(job.id),
    )
    job.status = "SENT"
    job.updated_at = _now()
    job.error = None
    await session.commit()
    try:
        response = await execute_connector_command(
            str(job.connector_id),
            str(job.company_id or ""),
            job.action,
            job.payload,
            command=command,
            timeout=get_settings().write_command_timeout_seconds,
        )
        job.status = "SUCCEEDED"
        job.result_payload = response.get("payload")
        job.finished_at = _now()
    except ConnectorOffline:
        job.status = "FAILED"
        job.error = "Connector is offline"
        job.finished_at = _now()
    except CommandUncertain as exc:
        job.status = "UNCERTAIN"
        job.error = f"Outcome unknown: {exc.reason}"
    except ConnectorCommandFailed as exc:
        job.status = "FAILED"
        job.error = exc.message
        job.finished_at = _now()
    await session.commit()
    return job


async def resolve_job(
    session: AsyncSession,
    organization_id: uuid.UUID,
    job_id: uuid.UUID,
    target_status: str,
    note: str | None = None,
) -> SyncJob:
    job = await get_job(session, organization_id, job_id)
    if job is None:
        raise HTTPException(404, "Job not found")
    if job.status != "UNCERTAIN":
        raise HTTPException(400, f"Cannot manually resolve job in status {job.status}")
    target_status = target_status.upper()
    if target_status not in ("SUCCEEDED", "FAILED"):
        raise HTTPException(400, "Target status must be SUCCEEDED or FAILED")
    job.status = target_status
    job.finished_at = _now()
    job.updated_at = _now()
    if note:
        job.error = f"Resolved manually: {note}"
    await session.commit()
    return job


async def delete_job(session: AsyncSession, organization_id: uuid.UUID, job_id: uuid.UUID) -> bool:
    job = await get_job(session, organization_id, job_id)
    if job is None:
        return False
    if job.status not in ("SUCCEEDED", "FAILED"):
        raise HTTPException(400, f"Cannot delete job in progress ({job.status})")
    await session.delete(job)
    await session.commit()
    return True
