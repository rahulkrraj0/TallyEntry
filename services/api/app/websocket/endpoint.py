import asyncio
import json
import logging
import time
from collections import deque

from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from pydantic import ValidationError

from app.core.config import get_settings
from app.core.database import SessionLocal
from app.domains.connectors.service import record_connector_event, record_connector_seen, verify_connector_token
from app.domains.jobs.service import apply_connector_event
from app.websocket.dispatcher import adapter
from app.websocket.manager import manager
from app.websocket.protocol import (
    COMMAND_ACCEPTED,
    CONNECTOR_HEARTBEAT,
    CONNECTOR_MESSAGE_TYPES,
    CONNECTOR_REGISTER,
    COMMAND_COMPLETED,
    COMMAND_FAILED,
    JOB_EVENT,
    RESPONSE_TYPES,
    Envelope,
)

logger = logging.getLogger("tallyentry.ws")
router = APIRouter()

# Close codes
WS_POLICY_VIOLATION = 1008
WS_MESSAGE_TOO_BIG = 1009
WS_TRY_AGAIN_LATER = 1013

DB_TOUCH_INTERVAL_SECONDS = 30


def _log(event: str, **fields) -> None:
    logger.info(json.dumps({"event": event, **fields}, default=str))


class RateLimiter:
    """Sliding one-second window."""

    def __init__(self, max_per_second: int):
        self.max = max_per_second
        self.stamps: deque[float] = deque()

    def allow(self) -> bool:
        now = time.monotonic()
        while self.stamps and now - self.stamps[0] > 1.0:
            self.stamps.popleft()
        if len(self.stamps) >= self.max:
            return False
        self.stamps.append(now)
        return True


@router.websocket("/ws/connectors")
async def connector_websocket(websocket: WebSocket):
    settings = get_settings()

    # Authenticate before accepting. Unknown or revoked devices are refused.
    token = websocket.headers.get("authorization", "").removeprefix("Bearer ").strip()
    connector = await verify_connector_token(token)
    if connector is None:
        _log("connector.auth_failed", client=getattr(websocket.client, "host", None))
        await websocket.close(code=WS_POLICY_VIOLATION)
        return

    connector_id = str(connector.id)
    connection = await manager.connect(connector_id, websocket)
    limiter = RateLimiter(settings.ws_max_messages_per_second)
    last_db_touch = 0.0
    _log("connector.connected", connector_id=connector_id, organization_id=str(connector.organization_id))
    await record_connector_seen(connector.id)
    async with SessionLocal() as session:
        current = await session.get(type(connector), connector.id)
        if current is not None:
            await record_connector_event(session, current, "connected")

    try:
        while True:
            try:
                raw = await asyncio.wait_for(
                    websocket.receive_text(), timeout=settings.ws_heartbeat_timeout_seconds
                )
            except asyncio.TimeoutError:
                # No message (heartbeat or otherwise) within the window: treat as offline.
                _log("connector.heartbeat_timeout", connector_id=connector_id)
                await websocket.close(code=WS_POLICY_VIOLATION)
                break

            if len(raw.encode()) > settings.ws_max_message_bytes:
                _log("connector.message_too_large", connector_id=connector_id)
                await websocket.close(code=WS_MESSAGE_TOO_BIG)
                break

            if not limiter.allow():
                _log("connector.rate_limited", connector_id=connector_id)
                await websocket.close(code=WS_TRY_AGAIN_LATER)
                break

            try:
                message = adapter.from_connector(json.loads(raw))
                envelope = Envelope.model_validate(message)
            except (json.JSONDecodeError, ValidationError, TypeError, KeyError, ValueError) as exc:
                # ValueError covers ConnectorProtocolError (malformed Bridge message).
                _log("connector.invalid_message", connector_id=connector_id, error=str(exc)[:200])
                continue  # drop malformed messages; connection stays up

            if envelope.type not in CONNECTOR_MESSAGE_TYPES:
                _log("connector.unknown_type", connector_id=connector_id, type=envelope.type)
                continue

            manager.touch(connector_id)
            await process_connector_message(connector, connector_id, envelope, message)

            now = time.monotonic()
            if now - last_db_touch > DB_TOUCH_INTERVAL_SECONDS:
                last_db_touch = now
                await record_connector_seen(connector.id)
    except WebSocketDisconnect:
        pass
    finally:
        await manager.disconnect(connector_id, connection)
        if not manager.is_online(connector_id):
            _log("connector.disconnected", connector_id=connector_id)
            async with SessionLocal() as session:
                current = await session.get(type(connector), connector.id)
                if current is not None:
                    await record_connector_event(session, current, "disconnected")


async def process_connector_message(connector, connector_id: str, envelope: Envelope, message: dict) -> None:
    if envelope.type == CONNECTOR_REGISTER:
        await record_connector_seen(connector.id, device_info=envelope.payload)
    elif envelope.type == CONNECTOR_HEARTBEAT:
        # Keep the latest heartbeat (Tally instances, loaded companies, job counters) as the device's info so an
        # operator can see which company GUIDs the machine reports. Liveness itself is recorded via manager.touch.
        await record_connector_seen(connector.id, device_info=envelope.payload)
    elif envelope.type == JOB_EVENT:
        await process_job_event(connector, connector_id, envelope)
    elif envelope.type == COMMAND_ACCEPTED:
        if envelope.correlation_id:
            manager.mark_accepted(connector_id, envelope.correlation_id)
    elif envelope.type in RESPONSE_TYPES:
        if not envelope.correlation_id or not manager.resolve(connector_id, message):
            # Late response (the caller already timed out) or unknown id.
            # The job layer should reconcile UNCERTAIN jobs instead of trusting this.
            _log("connector.unmatched_response", connector_id=connector_id, correlation_id=envelope.correlation_id)


async def process_job_event(connector, connector_id: str, envelope: Envelope) -> None:
    """A Bridge job lifecycle event.

    1. Persist it against the SyncJob it names (monotonic + idempotent: the Bridge delivers at-least-once, and
       an event may arrive long after the request that created the job has timed out).
    2. If a request is still waiting on this correlation id, release it right away.
    """
    payload = envelope.payload
    event = payload.get("event")
    try:
        async with SessionLocal() as session:
            changed = await apply_connector_event(session, connector.id, envelope.job_id or "", payload)
    except Exception:  # never let a DB hiccup kill the socket; the Bridge re-sends unacknowledged events
        logger.exception("job event could not be stored")
        return
    _log("connector.job_event", connector_id=connector_id, job_id=envelope.job_id, job_event=event, changed=changed)

    corr = envelope.correlation_id
    if not corr:
        return
    if event == "job.accepted":
        manager.mark_accepted(connector_id, corr)
    elif event == "job.completed":
        manager.resolve(
            connector_id,
            {
                "type": COMMAND_COMPLETED,
                "correlation_id": corr,
                "payload": {"voucher_id": payload.get("voucher_id"), "reconciled": bool(payload.get("reconciled"))},
            },
        )
    elif event == "job.failed":
        manager.resolve(
            connector_id,
            {
                "type": COMMAND_FAILED,
                "correlation_id": corr,
                "error": {"code": payload.get("error_code") or "TALLY_ERROR", "message": payload.get("error_message") or "Failed"},
            },
        )
    elif event == "job.uncertain":
        manager.resolve_uncertain(connector_id, corr, f"connector reported {payload.get('status') or 'uncertain'}")
