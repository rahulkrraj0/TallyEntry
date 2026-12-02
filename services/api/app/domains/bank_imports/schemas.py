import uuid
import datetime as dt
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class BankInfo(BaseModel):
    key: str
    label: str
    default_ledger: str = "Suspense"


class PostingState(BaseModel):
    """Derived from the transaction's SyncJob. NOT_POSTED until the user posts it."""

    status: str = "NOT_POSTED"  # NOT_POSTED | QUEUED | SENT | ACCEPTED | SUCCEEDED | FAILED | UNCERTAIN
    job_id: uuid.UUID | None = None
    error: str | None = None


class TransactionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    seq: int
    date: dt.date | None = None
    raw_date: str | None = None
    narration: str
    cheque_reference: str | None = None
    voucher_type: str | None = None
    debit: Decimal  # serialized as a decimal string
    credit: Decimal
    running_balance: Decimal | None = None
    ledger_name: str
    suggested_ledger_name: str | None = None
    suggestion_match_count: int = 0
    matched_rule_keyword: str | None = None
    rule_conflict: bool = False
    review_status: str
    confidence_status: str
    extraction_notes: list[str] = []
    issues: list[str] = []  # blocking problems right now; a row with issues cannot be approved or posted
    posting: PostingState = PostingState()


class BalanceMismatch(BaseModel):
    seq: int
    expected: Decimal
    reported: Decimal


class BalanceCheck(BaseModel):
    verifiable: bool  # False when the statement gave no running balances to check against
    ok: bool
    rows_checked: int
    mismatches: list[BalanceMismatch] = []
    expected_closing: Decimal | None = None
    reported_closing: Decimal | None = None
    note: str | None = None


class ImportSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    company_id: uuid.UUID
    source_filename: str
    template_id: uuid.UUID | None = None
    detected_bank: str | None = None
    bank_label: str | None = None
    bank_ledger_name: str | None = None
    status: str
    error: str | None = None
    opening_balance: Decimal | None = None
    closing_balance: Decimal | None = None
    warnings: list[str] = []
    created_at: dt.datetime
    counts: dict[str, int] = {}


class ImportDetail(ImportSummary):
    bank_account_number: str | None = None
    transactions: list[TransactionOut] = []
    balance_check: BalanceCheck | None = None


class ImportPatch(BaseModel):
    bank_ledger_name: str | None = Field(default=None, min_length=1, max_length=255)
    bank_account_number: str | None = Field(default=None, min_length=6, max_length=20, pattern=r"^\d+$")


class TransactionPatch(BaseModel):
    date: dt.date | None = None
    narration: str | None = Field(default=None, max_length=2000)
    ledger_name: str | None = Field(default=None, min_length=1, max_length=255)
    review_status: Literal["PENDING", "APPROVED", "SKIPPED"] | None = None


class BulkReview(BaseModel):
    transaction_ids: list[uuid.UUID] = Field(min_length=1, max_length=5000)
    review_status: Literal["PENDING", "APPROVED", "SKIPPED"] | None = None
    ledger_name: str | None = Field(default=None, min_length=1, max_length=255)


class LedgerAssignment(BaseModel):
    transaction_id: uuid.UUID
    ledger_name: str = Field(min_length=1, max_length=255)


class AutoLedgerAssignments(BaseModel):
    assignments: list[LedgerAssignment] = Field(min_length=1, max_length=5000)


class LedgerRuleCreate(BaseModel):
    keyword: str = Field(min_length=2, max_length=100)
    ledger_name: str = Field(min_length=1, max_length=255)


class LedgerRuleOut(BaseModel):
    id: uuid.UUID
    keyword: str
    ledger_name: str


class BankLedgerCreateResult(BaseModel):
    ledger_name: str
    status: Literal["SUCCEEDED", "FAILED", "UNCERTAIN"]
    job_id: uuid.UUID | None = None
    error: str | None = None


class PostRequest(BaseModel):
    # Companies with automatic voucher numbering: let Tally number the voucher (the reference then identifies it).
    auto_number: bool = True
    # Post even though the statement's running balances do not reconcile (or cannot be checked).
    acknowledge_balance_issues: bool = False


class PostResponse(BaseModel):
    import_id: uuid.UUID
    queued: int
    skipped_duplicates: int = 0
    job_ids: list[uuid.UUID]
    message: str


class Problem(BaseModel):
    seq: int | None = None
    code: str
    message: str


class ProblemDetail(BaseModel):
    detail: str
    problems: list[dict[str, Any]] = []
