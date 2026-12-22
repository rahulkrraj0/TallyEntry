import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator

from app.domains.documents.storage import UPLOAD_KINDS

Date = date


class DocumentOut(BaseModel):
    id: uuid.UUID
    kind: str
    filename: str
    content_type: str
    size_bytes: int
    sha256: str
    note: str | None
    meta: dict[str, Any]
    ocr_ready: bool = False
    ocr_required: bool = False
    created_at: datetime
    created_by: str


class DocumentUpdate(BaseModel):
    filename: str | None = Field(default=None, min_length=1, max_length=255)
    note: str | None = Field(default=None, max_length=1000)
    category: str | None = Field(default=None, max_length=100)
    tags: list[str] | None = Field(default=None, max_length=20)


class OCRPageTextRequest(BaseModel):
    pages: list[str] = Field(min_length=1, max_length=100)

    @field_validator("pages")
    @classmethod
    def validate_page_text(cls, pages: list[str]) -> list[str]:
        if any(not page.strip() for page in pages):
            raise ValueError("Every OCR page must contain recognized text.")
        if any(len(page) > 200_000 for page in pages) or sum(map(len, pages)) > 2_000_000:
            raise ValueError("OCR text is too large. Split the invoice into smaller files.")
        return [page.strip() for page in pages]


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
    product_code: str = ""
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
    seller_name: str = ""
    seller_gstin: str = ""
    buyer_name: str = ""
    buyer_gstin: str = ""
    requires_party_ledger: bool = False
    invoice_total: Decimal | None = None
    total: Decimal
    lines: list[ImportLine]
    inventory: list[ImportInventory] = Field(default_factory=list)
    errors: list[str]
    posting: PostingState | None = None


class ImportLineEdit(BaseModel):
    ledger: str = Field(max_length=255)
    amount: Decimal = Field(gt=0, max_digits=18, decimal_places=4)
    side: Literal["Dr", "Cr"]
    is_party: bool = False


class ImportInventoryEdit(BaseModel):
    stock_item: str = Field(max_length=255)
    quantity: Decimal = Field(gt=0, max_digits=18, decimal_places=4)
    unit: str = Field(default="", max_length=32)
    rate: Decimal = Field(ge=0, max_digits=18, decimal_places=4)
    amount: Decimal = Field(gt=0, max_digits=18, decimal_places=4)
    direction: Literal["in", "out"]
    hsn_code: str = Field(default="", max_length=32)
    product_code: str = Field(default="", max_length=100)
    gst_rate: Decimal | None = Field(default=None, ge=0, max_digits=8, decimal_places=4)
    additional_description: str = Field(default="", max_length=1000)


class ImportVoucherEdit(BaseModel):
    index: int = Field(ge=1)
    voucher_type: str = Field(max_length=255)
    date: Date | None = None
    reference: str = Field(max_length=255)
    narration: str = Field(max_length=1000)
    party: str = Field(default="", max_length=255)
    supplier_reference: str | None = Field(default=None, max_length=255)
    gstin: str = Field(default="", max_length=32)
    place_of_supply: str = Field(default="", max_length=255)
    invoice_total: Decimal | None = Field(default=None, ge=0, max_digits=18, decimal_places=2)
    seller_name: str = Field(default="", max_length=255)
    buyer_name: str = Field(default="", max_length=255)
    lines: list[ImportLineEdit] = Field(max_length=200)
    inventory: list[ImportInventoryEdit] = Field(default_factory=list, max_length=200)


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


class ImportLedgerMappings(BaseModel):
    ledger_mappings: dict[str, str] = Field(default_factory=dict, max_length=1000)
    voucher_type_mappings: dict[str, str] = Field(default_factory=dict, max_length=1000)
    stock_item_mappings: dict[str, str] = Field(default_factory=dict, max_length=1000)
    unit_mappings: dict[str, str] = Field(default_factory=dict, max_length=1000)

    @field_validator("ledger_mappings", "voucher_type_mappings", "stock_item_mappings", "unit_mappings")
    @classmethod
    def validate_master_mappings(cls, mappings: dict[str, str]) -> dict[str, str]:
        clean: dict[str, str] = {}
        seen_sources: set[str] = set()
        for source, target in mappings.items():
            source, target = source.strip(), target.strip()
            if not source or not target:
                raise ValueError("Master mapping names cannot be blank.")
            if len(source) > 255 or len(target) > 255:
                raise ValueError("Master mapping names cannot exceed 255 characters.")
            source_key = source.casefold()
            if source_key in seen_sources:
                raise ValueError("A source master can only be mapped once per type.")
            seen_sources.add(source_key)
            clean[source] = target
        return clean


class ImportPostRequest(ImportLedgerMappings):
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
    vouchers: list[ImportVoucherEdit] | None = Field(default=None, max_length=2000)


class ImportPreviewRequest(ImportLedgerMappings):
    voucher_type: str | None = Field(default=None, max_length=255)
    check_tally: bool = False
    target_company_id: uuid.UUID | None = None
    source_company_gstin: str | None = Field(default=None, max_length=32)
    sales_party_ledger: str | None = Field(default=None, max_length=255)
    template_id: uuid.UUID | None = None
    vouchers: list[ImportVoucherEdit] | None = Field(default=None, max_length=2000)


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
