import hashlib
import hmac
import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert as postgresql_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.database import SessionLocal
from app.core.security import (
    generate_device_token,
    generate_pairing_code,
    hash_device_token,
    hash_pairing_code,
)
from app.domains.connectors.models import Connector
from app.domains.connectors.repository import ConnectorRepository
from app.domains.billing.constants import TRIAL_DAYS
from app.domains.billing.models import OrganizationSubscription, TrialDevice


async def verify_connector_token(token: str) -> Connector | None:
    """Return the connector for a raw device token, or None if unknown/revoked.

    Revocation is checked here on every connect. To cut off an already
    connected device, call `revoke_connector` and close its socket.
    """
    if not token:
        return None
    async with SessionLocal() as session:
        connector = await ConnectorRepository(session).get_by_token_hash(hash_device_token(token))
    if connector is None or connector.revoked_at is not None:
        return None
    return connector


async def record_connector_seen(connector_id: uuid.UUID, device_info: dict | None = None) -> None:
    async with SessionLocal() as session:
        repo = ConnectorRepository(session)
        connector = await repo.get(connector_id)
        if connector is not None:
            if device_info is not None:
                previous = connector.device_info if isinstance(connector.device_info, dict) else {}
                events = previous.get("_connection_events")
                info = dict(device_info)
                fingerprints = info.pop("machine_fingerprints", [])
                if isinstance(events, list):
                    info["_connection_events"] = events[-100:]
                device_info = info
                if isinstance(fingerprints, list):
                    await _record_trial_device_fingerprints(
                        session, connector.organization_id, fingerprints
                    )
            await repo.touch(connector, device_info)


async def record_connector_event(
    session: AsyncSession, connector: Connector, event: str, message: str | None = None
) -> None:
    info = dict(connector.device_info or {}) if isinstance(connector.device_info, dict) else {}
    events = info.get("_connection_events")
    history = list(events) if isinstance(events, list) else []
    item = {"event": event, "occurred_at": datetime.now(timezone.utc).isoformat()}
    if message:
        item["message"] = message[:200]
    history.append(item)
    info["_connection_events"] = history[-100:]
    connector.device_info = info
    await session.commit()


def _new_pairing(connector: Connector) -> tuple[str, datetime]:
    code = generate_pairing_code()
    expires = datetime.now(timezone.utc) + timedelta(minutes=get_settings().pairing_code_ttl_minutes)
    connector.pairing_code_hash = hash_pairing_code(code)
    connector.pairing_expires_at = expires
    return code, expires


async def create_connector(
    session: AsyncSession, organization_id: uuid.UUID, name: str
) -> tuple[Connector, str, str, datetime]:
    """Create a connector; returns (connector, raw_device_token, raw_pairing_code, code_expiry). Both shown once.

    The device token is the original, still-supported way to connect (existing web UI shows it). The TallyEntry
    Bridge instead exchanges the pairing code for a token (`pair_connector`), which REPLACES this one, so the
    token is never typed into an installer.
    """
    token = generate_device_token()
    connector = Connector(organization_id=organization_id, name=name, token_hash=hash_device_token(token))
    code, expires = _new_pairing(connector)
    await ConnectorRepository(session).add(connector)
    return connector, token, code, expires


async def issue_pairing_code(session: AsyncSession, connector: Connector) -> tuple[str, datetime]:
    """(Re-)issue a pairing code, e.g. for a reinstalled PC. The current token keeps working until the new
    pairing completes, at which point it is replaced."""
    code, expires = _new_pairing(connector)
    await session.commit()
    return code, expires


async def pair_connector(
    session: AsyncSession, code: str, device_id: str, machine_fingerprints: list[str] | None = None
) -> tuple[Connector, str] | None:
    """Exchange a one-time code for a device token. Returns None for any invalid/expired/used code (no oracle).

    Single use is enforced by the database: the UPDATE only matches while the code hash is still set, so two
    concurrent exchanges of the same code cannot both succeed.
    """
    code_hash = hash_pairing_code(code)
    connector = (
        await session.execute(select(Connector).where(Connector.pairing_code_hash == code_hash))
    ).scalar_one_or_none()
    now = datetime.now(timezone.utc)
    if (
        connector is None
        or connector.revoked_at is not None
        or connector.pairing_expires_at is None
        or _aware(connector.pairing_expires_at) < now
    ):
        return None

    token = generate_device_token()
    res = await session.execute(
        update(Connector)
        .where(Connector.id == connector.id, Connector.pairing_code_hash == code_hash)
        .values(
            token_hash=hash_device_token(token),
            pairing_code_hash=None,
            pairing_expires_at=None,
            paired_at=now,
            device_id=device_id,
        )
    )
    await session.commit()
    if (res.rowcount or 0) != 1:
        return None
    await session.refresh(connector)
    await _record_trial_device_fingerprints(session, connector.organization_id, machine_fingerprints or [])
    return connector, token


async def _record_trial_device_fingerprints(
    session: AsyncSession, organization_id: uuid.UUID, machine_fingerprints: list[str]
) -> None:
    fingerprints = {
        fingerprint.lower()
        for fingerprint in machine_fingerprints
        if isinstance(fingerprint, str)
        and len(fingerprint) == 64
        and all(character in "0123456789abcdefABCDEF" for character in fingerprint)
    }
    if not fingerprints:
        return

    subscription = (
        await session.execute(
            select(OrganizationSubscription).where(
                OrganizationSubscription.organization_id == organization_id
            )
        )
    ).scalar_one_or_none()
    if subscription is None or subscription.status not in {"trial_pending", "trial"}:
        return
    if subscription.status == "trial":
        expiry = _aware(subscription.expires_at) if subscription.expires_at else None
        if expiry is None or expiry <= datetime.now(timezone.utc):
            return

    settings = get_settings()
    secret = (settings.trial_device_hash_secret or settings.jwt_secret).encode("utf-8")
    hashes = {
        hmac.new(secret, fingerprint.encode("ascii"), hashlib.sha256).hexdigest()
        for fingerprint in fingerprints
    }
    known_devices = (
        await session.execute(
            select(TrialDevice).where(TrialDevice.fingerprint_hash.in_(hashes))
        )
    ).scalars().all()
    if any(device.organization_id != organization_id for device in known_devices):
        if subscription.status == "trial_pending":
            subscription.status = "pending"
            subscription.starts_at = None
            subscription.expires_at = None
            await session.commit()
        return

    known_hashes = {device.fingerprint_hash for device in known_devices}
    new_devices = [
        {
            "id": uuid.uuid4(),
            "fingerprint_hash": fingerprint_hash,
            "organization_id": organization_id,
            "created_at": datetime.now(timezone.utc),
        }
        for fingerprint_hash in hashes - known_hashes
    ]
    if new_devices:
        insert = (
            postgresql_insert(TrialDevice)
            if session.get_bind().dialect.name == "postgresql"
            else sqlite_insert(TrialDevice)
        )
        await session.execute(
            insert.on_conflict_do_nothing(index_elements=[TrialDevice.fingerprint_hash]).values(new_devices)
        )

    claimed_devices = (
        await session.execute(
            select(TrialDevice).where(TrialDevice.fingerprint_hash.in_(hashes))
        )
    ).scalars().all()
    has_conflict = any(device.organization_id != organization_id for device in claimed_devices)
    if subscription.status == "trial_pending":
        if has_conflict:
            subscription.status = "pending"
            subscription.starts_at = None
            subscription.expires_at = None
        else:
            started_at = datetime.now(timezone.utc)
            subscription.status = "trial"
            subscription.starts_at = started_at
            subscription.expires_at = started_at + timedelta(days=TRIAL_DAYS)
    await session.commit()


def _aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)  # SQLite returns naive datetimes
