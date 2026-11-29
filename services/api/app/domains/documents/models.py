import uuid
from datetime import datetime, timezone

from sqlalchemy import BigInteger, DateTime, String, Text, UniqueConstraint, Uuid
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base, JsonType


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Document(Base):
    """A file in the Document Center (or a generated export). The bytes live on disk under a generated name; this row is the index.

    kind: pdf | invoice | xml | excel | export.  `import_state` records, per voucher of an XML/Excel import, what posting did, so
    posting the same document twice never creates a voucher twice.  `meta` holds an export's report name and parameters.
    """

    __tablename__ = "documents"
    __table_args__ = (UniqueConstraint("organization_id", "company_id", "kind", "sha256", name="uq_document_file"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    organization_id: Mapped[uuid.UUID] = mapped_column(Uuid, index=True)
    company_id: Mapped[uuid.UUID] = mapped_column(Uuid, index=True)
    created_by: Mapped[str] = mapped_column(String(64))
    kind: Mapped[str] = mapped_column(String(16), index=True)
    filename: Mapped[str] = mapped_column(String(255))
    content_type: Mapped[str] = mapped_column(String(128))
    size_bytes: Mapped[int] = mapped_column(BigInteger)
    sha256: Mapped[str] = mapped_column(String(64))
    storage_name: Mapped[str] = mapped_column(String(64))
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    meta: Mapped[dict] = mapped_column(JsonType, default=dict)
    import_state: Mapped[dict] = mapped_column(JsonType, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)
