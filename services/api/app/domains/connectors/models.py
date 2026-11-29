import uuid
from datetime import datetime, timezone

from sqlalchemy import DateTime, String, Uuid
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base, JsonType


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Connector(Base):
    """A registered Windows device running the TallyEntry Tally connector."""

    __tablename__ = "connectors"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    organization_id: Mapped[uuid.UUID] = mapped_column(Uuid, index=True)
    name: Mapped[str] = mapped_column(String(255))
    # SHA-256 of the device token. The raw token is never stored.
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    # One-time pairing code (SHA-256 of the normalized code), valid until pairing_expires_at. Cleared on use.
    pairing_code_hash: Mapped[str | None] = mapped_column(String(64), index=True, nullable=True)
    pairing_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    paired_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    device_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # Free-form info sent in connector.register (hostname, connector version, Tally version...).
    device_info: Mapped[dict | None] = mapped_column(JsonType, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
