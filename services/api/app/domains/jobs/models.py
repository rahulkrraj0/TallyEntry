import uuid
from datetime import datetime, timezone

from sqlalchemy import DateTime, String, Text, Uuid
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base, JsonType


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class SyncJob(Base):
    """One connector operation. Statuses:

    QUEUED -> SENT -> SUCCEEDED | FAILED | UNCERTAIN

    FAILED means the connector reported a definitive failure (or the command was
    never sent). UNCERTAIN means it may have been applied in Tally (timeout or
    disconnect after sending) and must be reconciled before any retry.
    """

    __tablename__ = "sync_jobs"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    organization_id: Mapped[uuid.UUID] = mapped_column(Uuid, index=True)
    company_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, index=True, nullable=True)
    connector_id: Mapped[uuid.UUID] = mapped_column(Uuid, index=True)
    created_by: Mapped[str] = mapped_column(String(64))
    action: Mapped[str] = mapped_column(String(64))
    correlation_id: Mapped[str] = mapped_column(String(64), index=True)
    status: Mapped[str] = mapped_column(String(16), default="QUEUED", index=True)
    request_payload: Mapped[dict] = mapped_column(JsonType, default=dict)
    result_payload: Mapped[dict | None] = mapped_column(JsonType, nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
