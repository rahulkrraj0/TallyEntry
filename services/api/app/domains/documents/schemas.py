import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, Field

from app.domains.documents.storage import UPLOAD_KINDS


class DocumentOut(BaseModel):
    id: uuid.UUID
    kind: str
    filename: str
    content_type: str
    size_bytes: int
    sha256: str
    note: str | None
    meta: dict[str, Any]
    created_at: datetime
    created_by: str


class DocumentUpdate(BaseModel):
    filename: str | None = Field(default=None, min_length=1, max_length=255)
    note: str | None = Field(default=None, max_length=1000)
    category: str | None = Field(default=None, max_length=100)
    tags: list[str] | None = Field(default=None, max_length=20)


class DocumentPage(BaseModel):
    items: list[DocumentOut]
    total: int
    limit: int
    offset: int
    counts_by_kind: dict[str, int]


class ImportLine(BaseModel):
    ledger: str
    amount: Decimal
    side: Literal["Dr", "Cr"]
    is_party: bool = False


class ImportInventory(BaseModel):
    stock_item: str
    quantity: Decimal
    unit: str = ""
    rate: Decimal
    amount: Decimal
    direction: Literal["in", "out"]
    hsn_code: str = ""
    gst_rate: Decimal | None = None
    additional_description: str = ""


class PostingState(BaseModel):
    status: str                       # SUCCEEDED | FAILED | UNCERTAIN | SKIPPED
    job_id: str | None = None
    error: str | None = None


class ImportVoucher(BaseModel):
    index: int
    voucher_type: str
    date: date | None
    reference: str
    narration: str
    party: str = ""
    supplier_reference: str | None = None
    gstin: str = ""
    place_of_supply: str = ""
    original_reference: str = ""
    original_date: date | None = None
    source_company_name: str = ""
    source_company_gstin: str = ""
    requires_party_ledger: bool = False
    invoice_total: Decimal | None = None
    total: Decimal
    lines: list[ImportLine]
    inventory: list[ImportInventory] = Field(default_factory=list)
    errors: list[str]
    posting: PostingState | None = None


class ImportSourceCompany(BaseModel):
    name: str
    gstin: str


class ImportPreview(BaseModel):
    document_id: uuid.UUID
    kind: str
    vouchers: list[ImportVoucher]
    valid_count: int
    error_count: int
    posted_count: int
    warnings: list[str]
    checked_against_tally: bool
    source_companies: list[ImportSourceCompany] = Field(default_factory=list)


class ImportPostRequest(BaseModel):
    voucher_type: str | None = Field(
        default=None,
        max_length=255,
        description="Excel/CSV default voucher type, or Sales/Purchase override for a PDF invoice",
    )
    auto_number: bool = False
    limit: int = Field(default=100, ge=1, le=200, description="Vouchers posted per call; call again to continue")
    target_company_id: uuid.UUID | None = None
    template_id: uuid.UUID | None = None
    source_company_gstin: str | None = Field(default=None, max_length=32)
    sales_party_ledger: str | None = Field(default=None, max_length=255)


class ImportPostResult(BaseModel):
    document_id: uuid.UUID
    attempted: int
    succeeded: int
    failed: int
    uncertain: int
    skipped: int
    remaining: int
    results: list[ImportVoucher]


ExportReport = Literal[
    "daybook", "sales-register", "purchase-register", "trial-balance", "profit-loss", "balance-sheet", "ledger",
    "receivables", "payables", "stock-summary", "stock-valuation",
]


class ExportRequest(BaseModel):
    report: ExportReport
    from_date: date | None = None
    to_date: date | None = None
    as_on: date | None = None
    ledger: str | None = Field(default=None, max_length=255, description="Required for the 'ledger' report")
    hide_zero: bool = True
