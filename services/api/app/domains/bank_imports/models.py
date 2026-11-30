import uuid
from datetime import date, datetime, timezone
from decimal import Decimal

from sqlalchemy import Date, DateTime, ForeignKey, Integer, Numeric, String, Text, UniqueConstraint, Uuid
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base, JsonType


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class BankImport(Base):
    """One uploaded bank statement and the draft transactions extracted from it.

    The uploaded file itself is NOT kept: it is deleted as soon as extraction ends. Only the extracted rows and
    the file's SHA-256 (for duplicate-upload detection) are stored.
    """

    __tablename__ = "bank_imports"
    __table_args__ = (UniqueConstraint("organization_id", "company_id", "source_sha256", name="uq_bank_import_file"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    organization_id: Mapped[uuid.UUID] = mapped_column(Uuid, index=True)
    company_id: Mapped[uuid.UUID] = mapped_column(Uuid, index=True)
    created_by: Mapped[str] = mapped_column(String(64))
    source_filename: Mapped[str] = mapped_column(String(255))
    source_sha256: Mapped[str] = mapped_column(String(64))
    template_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("import_templates.id", ondelete="SET NULL"), nullable=True, index=True
    )
    detected_bank: Mapped[str | None] = mapped_column(String(32), nullable=True)
    bank_label: Mapped[str | None] = mapped_column(String(128), nullable=True)
    # The Tally ledger of the bank account the statement belongs to. Chosen by the user before posting.
    bank_ledger_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    bank_account_number: Mapped[str | None] = mapped_column(String(64), nullable=True)
    opening_balance: Mapped[Decimal | None] = mapped_column(Numeric(18, 2), nullable=True)
    closing_balance: Mapped[Decimal | None] = mapped_column(Numeric(18, 2), nullable=True)
    # PROCESSING -> READY | FAILED. Posting progress lives on each transaction's SyncJob, not here.
    status: Mapped[str] = mapped_column(String(16), default="PROCESSING", index=True)
    warnings: Mapped[list] = mapped_column(JsonType, default=list)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class BankImportTransaction(Base):
    __tablename__ = "bank_import_transactions"
    __table_args__ = (UniqueConstraint("import_id", "seq", name="uq_bank_import_txn_seq"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    import_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("bank_imports.id", ondelete="CASCADE"), index=True)
    seq: Mapped[int] = mapped_column(Integer)  # 1-based position in the statement
    txn_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    raw_date: Mapped[str | None] = mapped_column(String(64), nullable=True)  # as extracted when it was not a clean date
    narration: Mapped[str] = mapped_column(Text, default="")
    cheque_reference: Mapped[str | None] = mapped_column(String(64), nullable=True)
    voucher_type: Mapped[str | None] = mapped_column(String(255), nullable=True)
    debit: Mapped[Decimal] = mapped_column(Numeric(18, 2), default=Decimal("0.00"))  # money out of the bank
    credit: Mapped[Decimal] = mapped_column(Numeric(18, 2), default=Decimal("0.00"))  # money into the bank
    running_balance: Mapped[Decimal | None] = mapped_column(Numeric(18, 2), nullable=True)
    ledger_name: Mapped[str] = mapped_column(String(255), default="Suspense")  # the counter-ledger
    # PENDING -> APPROVED | SKIPPED. Only APPROVED rows are ever posted.
    review_status: Mapped[str] = mapped_column(String(16), default="PENDING", index=True)
    confidence_status: Mapped[str] = mapped_column(String(32), default="needs_review")
    extraction_notes: Mapped[list] = mapped_column(JsonType, default=list)
    # Set when the row is posted: what was actually sent, used to catch the same transaction in an overlapping statement.
    posted_fingerprint: Mapped[str | None] = mapped_column(String(64), index=True, nullable=True)
    job_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True, index=True)  # the SyncJob that posts it


class BankLedgerRule(Base):
    """Company-scoped narration phrase rules for assigning a statement's counter-ledger."""

    __tablename__ = "bank_ledger_rules"
    __table_args__ = (
        UniqueConstraint("organization_id", "company_id", "keyword", name="uq_bank_ledger_rule_keyword"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    organization_id: Mapped[uuid.UUID] = mapped_column(Uuid, index=True)
    company_id: Mapped[uuid.UUID] = mapped_column(Uuid, index=True)
    keyword: Mapped[str] = mapped_column(String(100))
    ledger_name: Mapped[str] = mapped_column(String(255))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)
