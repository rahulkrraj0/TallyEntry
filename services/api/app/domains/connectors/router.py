import re
import time
import uuid
from collections import deque
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.database import get_session
from app.core.dependencies import get_current_user, require_admin, require_verified_admin
from app.core.security import CurrentUser
from app.domains.companies import service as companies_service
from app.domains.connectors import service
from app.domains.connectors.repository import ConnectorRepository
from app.domains.connectors.schemas import (
    ConnectorCreate,
    ConnectorCreated,
    ConnectorResponse,
    ConnectorLogResponse,
    ConnectorTestResponse,
    ConnectorUpdate,
    PairRequest,
    PairResponse,
    PairingCodeIssued,
)
from app.websocket.manager import manager

router = APIRouter(prefix="/connectors", tags=["Connectors"])


def _to_response(connector) -> ConnectorResponse:
    device_info = dict(connector.device_info) if isinstance(connector.device_info, dict) else connector.device_info
    if isinstance(device_info, dict):
        device_info.pop("_connection_events", None)
    return ConnectorResponse(
        id=connector.id,
        name=connector.name,
        online=manager.is_online(str(connector.id)),
        paired=connector.paired_at is not None,
        last_seen_at=connector.last_seen_at,
        revoked=connector.revoked_at is not None,
        device_info=device_info,
    )


async def _owned_connector(session: AsyncSession, connector_id: uuid.UUID, user: CurrentUser):
    connector = await ConnectorRepository(session).get(connector_id)
    # 404 (not 403) so other organizations' connectors are not revealed.
    if connector is None or str(connector.organization_id) != user.organization_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Connector not found")
    return connector


@router.get("", response_model=list[ConnectorResponse])
async def list_connectors(
    user: CurrentUser = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
):
    connectors = await ConnectorRepository(session).list_for_org(uuid.UUID(user.organization_id))
    return [_to_response(c) for c in connectors]


@router.get("/{connector_id}", response_model=ConnectorResponse)
async def get_connector(
    connector_id: uuid.UUID,
    user: CurrentUser = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
):
    connector = await _owned_connector(session, connector_id, user)
    return _to_response(connector)


@router.patch("/{connector_id}", response_model=ConnectorResponse)
async def update_connector(
    connector_id: uuid.UUID,
    data: ConnectorUpdate,
    user: CurrentUser = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
):
    connector = await _owned_connector(session, connector_id, user)
    connector.name = data.name.strip()
    await session.commit()
    await service.record_connector_event(session, connector, "renamed", connector.name)
    return _to_response(connector)


@router.delete("/{connector_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_connector(
    connector_id: uuid.UUID,
    user: CurrentUser = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
):
    connector = await _owned_connector(session, connector_id, user)
    if connector.revoked_at is None:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Connector must be revoked before deletion")
    await session.delete(connector)
    await session.commit()



@router.post("", response_model=ConnectorCreated, status_code=status.HTTP_201_CREATED)
async def create_connector(
    data: ConnectorCreate,
    user: CurrentUser = Depends(require_verified_admin),
    session: AsyncSession = Depends(get_session),
):
    connector, token, code, expires = await service.create_connector(session, uuid.UUID(user.organization_id), data.name)
    await service.record_connector_event(session, connector, "registered")
    return ConnectorCreated(
        **_to_response(connector).model_dump(), device_token=token, pairing_code=code, pairing_expires_at=expires
    )


@router.post("/{connector_id}/pairing-code", response_model=PairingCodeIssued)
async def issue_pairing_code(
    connector_id: uuid.UUID,
    user: CurrentUser = Depends(require_verified_admin),
    session: AsyncSession = Depends(get_session),
):
    """Issue a fresh one-time code, e.g. to re-pair a reinstalled PC. Pairing replaces the device token."""
    connector = await _owned_connector(session, connector_id, user)
    if connector.revoked_at is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, "Connector has been revoked")
    code, expires = await service.issue_pairing_code(session, connector)
    await service.record_connector_event(session, connector, "pairing_code_issued")
    return PairingCodeIssued(connector_id=connector.id, pairing_code=code, pairing_expires_at=expires)


class _AttemptLimiter:
    """Sliding-window limiter for the unauthenticated pairing endpoint (in-process; the API is single-process)."""

    def __init__(self) -> None:
        self.by_key: dict[str, deque[float]] = {}

    def allow(self, key: str, limit: int, window: float) -> bool:
        now = time.monotonic()
        q = self.by_key.setdefault(key, deque())
        while q and now - q[0] > window:
            q.popleft()
        if len(q) >= limit:
            return False
        q.append(now)
        return True


_limiter = _AttemptLimiter()


@router.post("/pair", response_model=PairResponse)
async def pair_connector(
    data: PairRequest,
    request: Request,
    session: AsyncSession = Depends(get_session),
):
    """Called by the Bridge (no user auth): exchange a one-time pairing code for the device token.

    Every failure looks the same (401) so the endpoint cannot be used to learn which codes exist.
    """
    if len(data.machine_fingerprints) > 16 or any(
        re.fullmatch(r"[a-fA-F0-9]{64}", fingerprint) is None
        for fingerprint in data.machine_fingerprints
    ):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Invalid pairing request")

    settings = get_settings()
    client = getattr(request.client, "host", "unknown")
    if not _limiter.allow(f"ip:{client}", settings.pairing_attempts_per_ip_per_5min, 300) or not _limiter.allow(
        "global", settings.pairing_attempts_global_per_minute, 60
    ):
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, "Too many pairing attempts; try again later")

    paired = await service.pair_connector(
        session,
        data.code,
        data.device_id,
        list(dict.fromkeys(fingerprint.lower() for fingerprint in data.machine_fingerprints)),
    )
    if paired is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid or expired pairing code")
    connector, token = paired
    await service.record_connector_event(session, connector, "paired")

    # Re-pairing replaced the token: drop any socket still open under the old one.
    live = manager.connections.get(str(connector.id))
    if live is not None:
        await manager.disconnect(str(connector.id), live)
        try:
            await live.websocket.close(code=1008)
        except Exception:
            pass
    return PairResponse(connector_id=connector.id, device_token=token)


@router.post("/{connector_id}/revoke", response_model=ConnectorResponse)
async def revoke_connector(
    connector_id: uuid.UUID,
    user: CurrentUser = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
):
    connector = await _owned_connector(session, connector_id, user)

    connector.revoked_at = datetime.now(timezone.utc)
    connector.pairing_code_hash = None  # a revoked connector can never be paired again
    connector.pairing_expires_at = None
    await service.record_connector_event(session, connector, "revoked")

    # Cut off a live socket immediately, not only at the next connect.
    live = manager.connections.get(str(connector.id))
    if live is not None:
        await manager.disconnect(str(connector.id), live)
        try:
            await live.websocket.close(code=1008)
        except Exception:
            pass
    return _to_response(connector)


@router.post("/{connector_id}/test", response_model=ConnectorTestResponse)
async def test_connector(
    connector_id: uuid.UUID,
    user: CurrentUser = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
):
    connector = await _owned_connector(session, connector_id, user)
    if connector.revoked_at is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, "Connector has been revoked")
    if not manager.is_online(str(connector.id)):
        await service.record_connector_event(session, connector, "test_failed", "Connector is offline")
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Connector is offline")
    try:
        companies = await companies_service.discover_companies(session, connector)
    except ConnectorOffline:
        await service.record_connector_event(session, connector, "test_failed", "Connector is offline")
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Connector is offline")
    except CommandUncertain as exc:
        await service.record_connector_event(session, connector, "test_failed", "Connector did not respond")
        raise HTTPException(status.HTTP_504_GATEWAY_TIMEOUT, f"Connector did not respond: {exc.reason}")
    except ConnectorCommandFailed as exc:
        await service.record_connector_event(session, connector, "test_failed", exc.message)
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, exc.message)
    except companies_service.DiscoveryResponseError as exc:
        await service.record_connector_event(session, connector, "test_failed", "Unexpected discovery response")
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, str(exc))

    tested_at = datetime.now(timezone.utc)
    await service.record_connector_event(session, connector, "test_succeeded", f"Found {len(companies)} company(ies)")
    return ConnectorTestResponse(success=True, tested_at=tested_at, company_count=len(companies), message="Tally connection is working")


@router.get("/{connector_id}/logs", response_model=list[ConnectorLogResponse])
async def connector_logs(
    connector_id: uuid.UUID,
    limit: int = 50,
    user: CurrentUser = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
):
    connector = await _owned_connector(session, connector_id, user)
    if not 1 <= limit <= 100:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "limit must be between 1 and 100")
    info = connector.device_info if isinstance(connector.device_info, dict) else {}
    events = info.get("_connection_events", [])
    if not isinstance(events, list):
        return []
    return [ConnectorLogResponse.model_validate(event) for event in reversed(events[-limit:])]
