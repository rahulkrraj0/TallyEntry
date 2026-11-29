import uuid
from datetime import date, datetime, timezone

from sqlalchemy import Date, DateTime, String, UniqueConstraint, Uuid
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class TallyCompany(Base):
    """A company discovered in Tally, identified by its Tally GUID."""

    __tablename__ = "tally_companies"
    __table_args__ = (UniqueConstraint("organization_id", "tally_guid", name="uq_tally_company_org_guid"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    organization_id: Mapped[uuid.UUID] = mapped_column(Uuid, index=True)
    connector_id: Mapped[uuid.UUID] = mapped_column(Uuid, index=True)
    tally_guid: Mapped[str] = mapped_column(String(128))
    name: Mapped[str] = mapped_column(String(255))
    display_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    gstin: Mapped[str | None] = mapped_column(String(15), nullable=True)
    gst_state: Mapped[str | None] = mapped_column(String(100), nullable=True)
    gst_registration_type: Mapped[str | None] = mapped_column(String(32), nullable=True)
    tally_version: Mapped[str | None] = mapped_column(String(64), nullable=True)
    financial_year_start: Mapped[date | None] = mapped_column(Date, nullable=True)
    financial_year_end: Mapped[date | None] = mapped_column(Date, nullable=True)
    last_discovered_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
