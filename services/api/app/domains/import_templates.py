"""Organization-scoped reusable column and PDF-text mappings for document imports."""

from __future__ import annotations

import csv
import io
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import DateTime, ForeignKey, Integer, String, UniqueConstraint, Uuid, case, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base, JsonType, get_session
from app.core.dependencies import CompanyContext, get_company_access, get_company_upload_access
from app.domains.documents import parsers
from app.domains.documents.models import Document
from app.domains.documents.storage import DocumentError, path_for
from app.domains.billing.router import require_platform_admin
from app.core.security import CurrentUser
from app.domains.auth.models import Organization
from app.domains.companies.models import TallyCompany


class ImportTemplate(Base):
    __tablename__ = "import_templates"
    __table_args__ = (
        UniqueConstraint("organization_id", "company_id", "kind", "name", name="uq_import_template_name"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    organization_id: Mapped[uuid.UUID] = mapped_column(Uuid, index=True)
    company_id: Mapped[uuid.UUID] = mapped_column(Uuid, index=True)
    created_by: Mapped[str] = mapped_column(String(64))
    name: Mapped[str] = mapped_column(String(100))
    kind: Mapped[str] = mapped_column(String(32), index=True)
    file_format: Mapped[str] = mapped_column(String(16))
    mapping: Mapped[dict] = mapped_column(JsonType, default=dict)
    successful_uses: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    review_status: Mapped[str] = mapped_column(String(16), default="none", server_default="none")
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    reviewed_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    review_note: Mapped[str | None] = mapped_column(String(500), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))


class ImportTemplateUse(Base):
    __tablename__ = "import_template_uses"
    __table_args__ = (
        UniqueConstraint("template_id", "source_type", "source_id", name="uq_import_template_use_source"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    template_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("import_templates.id", ondelete="CASCADE"), index=True
    )
    source_type: Mapped[str] = mapped_column(String(24))
    source_id: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))


class TemplateCreate(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    kind: Literal["bank_statement", "invoice"]
    file_format: Literal["spreadsheet", "pdf"]
    mapping: dict[str, str] = Field(min_length=1, max_length=20)


class TemplateUpdate(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    mapping: dict[str, str] = Field(min_length=1, max_length=20)


class TemplateOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    kind: str
    file_format: str
    mapping: dict[str, str]
    created_at: datetime


class InspectOut(BaseModel):
    file_format: Literal["spreadsheet", "pdf"]
    columns: list[str]
    sample_rows: list[list[str]]
    text_lines: list[str]


class TemplateReviewUpdate(BaseModel):
    status: Literal["approved", "rejected"]
    note: str | None = Field(default=None, max_length=500)


class TemplateReviewOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    organization_id: uuid.UUID
    organization_name: str
    company_id: uuid.UUID
    company_name: str
    name: str
    kind: str
    file_format: str
    mapping: dict[str, str]
    successful_uses: int
    review_status: str
    created_at: datetime
    reviewed_at: datetime | None
    reviewed_by: str | None
    review_note: str | None


BANK_FIELDS = {
    "date", "narration", "debit", "credit", "amount", "type", "balance", "reference",
    "opening_balance", "account_number", "voucher_number", "voucher_type", "ledger",
}
INVOICE_FIELDS = {"date", "number", "ledger", "debit", "credit", "narration"}
PDF_INVOICE_FIELDS = {
    "date", "number", "narration",
    "debit_ledger", "debit_amount", "credit_ledger", "credit_amount",
    "party_name", "taxable_amount", "cgst_amount", "sgst_amount", "igst_amount", "round_off", "invoice_total",
}
_router = APIRouter(prefix="/companies/{company_id}/import-templates", tags=["Import templates"])
_admin_router = APIRouter(prefix="/admin/import-templates", tags=["Platform import-template review"])
REVIEW_AFTER_SUCCESSFUL_USES = 10
_MAX_INSPECT_BYTES = 25 * 1024 * 1024
_MAX_PDF_PAGES = 100
_MAX_PDF_TEXT = 2_000_000


def _out(template: ImportTemplate) -> TemplateOut:
    return TemplateOut.model_validate(template)


def _scope(ctx: CompanyContext):
    return (
        ImportTemplate.organization_id == ctx.company.organization_id,
        ImportTemplate.company_id == ctx.company.id,
    )


async def list_matching_templates(
    session: AsyncSession,
    ctx: CompanyContext,
    kind: str,
    file_format: str,
) -> list[ImportTemplate]:
    """Return company templates for a given kind and file format, proven/newest first."""
    rows = (
        await session.execute(
            select(ImportTemplate)
            .where(*_scope(ctx), ImportTemplate.kind == kind, ImportTemplate.file_format == file_format)
            .order_by(ImportTemplate.successful_uses.desc(), ImportTemplate.created_at.desc())
        )
    ).scalars().all()
    return list(rows)


async def get_template(
    session: AsyncSession, ctx: CompanyContext, template_id: uuid.UUID, kind: str
) -> ImportTemplate:
    template = (
        await session.execute(
            select(ImportTemplate).where(
                *_scope(ctx), ImportTemplate.id == template_id, ImportTemplate.kind == kind
            )
        )
    ).scalar_one_or_none()
    if template is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Import template not found")
    return template


async def record_successful_use(
    session: AsyncSession,
    template_id: uuid.UUID,
    source_type: Literal["document_import", "bank_import"],
    source_id: uuid.UUID,
) -> bool:
    """Count each successfully-posted import once, regardless of retries or status polling."""
    values = {
        "id": uuid.uuid4(),
        "template_id": template_id,
        "source_type": source_type,
        "source_id": str(source_id),
    }
    dialect = session.get_bind().dialect.name
    if dialect == "postgresql":
        stmt = pg_insert(ImportTemplateUse).values(**values).on_conflict_do_nothing(
            index_elements=["template_id", "source_type", "source_id"]
        )
    elif dialect == "sqlite":
        stmt = sqlite_insert(ImportTemplateUse).values(**values).on_conflict_do_nothing(
            index_elements=["template_id", "source_type", "source_id"]
        )
    else:
        raise RuntimeError(f"Import-template usage tracking does not support database dialect '{dialect}'.")
    inserted = await session.execute(stmt)
    if not inserted.rowcount:
        return False
    await session.execute(
        update(ImportTemplate)
        .where(ImportTemplate.id == template_id)
        .values(
            successful_uses=ImportTemplate.successful_uses + 1,
            review_status=case(
                (
                    (ImportTemplate.successful_uses + 1 > REVIEW_AFTER_SUCCESSFUL_USES)
                    & (ImportTemplate.review_status == "none"),
                    "pending",
                ),
                else_=ImportTemplate.review_status,
            ),
        )
    )
    return True


def validate_mapping(body: TemplateCreate) -> None:
    allowed = BANK_FIELDS if body.kind == "bank_statement" else (
        PDF_INVOICE_FIELDS if body.file_format == "pdf" else INVOICE_FIELDS
    )
    unknown = set(body.mapping) - allowed
    if unknown:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, f"Unsupported mapping field(s): {', '.join(sorted(unknown))}.")
    if any(not value.strip() or len(value) > 160 for value in body.mapping.values()):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Each mapped column or PDF label must contain 1 to 160 characters.")
    if body.file_format == "spreadsheet" and len({value.strip().casefold() for value in body.mapping.values()}) != len(body.mapping):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Map each spreadsheet column to only one field.")
    if body.kind == "bank_statement":
        keys = set(body.mapping)
        if not ({"date", "narration"} <= keys and (
            bool(keys & {"debit", "credit"}) or {"amount", "type"} <= keys
        )):
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_ENTITY,
                "Map Date and Narration, plus Debit/Credit or both Amount and Type.",
            )
    elif body.file_format == "spreadsheet":
        if not {"date", "ledger", "debit", "credit"} <= set(body.mapping):
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_ENTITY,
                "Map Date, Ledger, Debit, and Credit.",
            )
    else:
        keys = set(body.mapping)
        has_two_line = {"date", "debit_ledger", "debit_amount", "credit_ledger", "credit_amount"} <= keys
        has_gst_bill = {"date", "party_name", "invoice_total"} <= keys
        if not (has_two_line or has_gst_bill):
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_ENTITY,
                "For a PDF invoice, map Date plus either Party & Invoice Total (GST) or Debit & Credit ledger/amount.",
            )


def _normalized_mapping(mapping: dict[str, str]) -> dict[str, str]:
    return {key.strip(): value.strip().casefold() for key, value in mapping.items() if value.strip()}


def _sample_text_lines(lines: list[str], head: int = 50, tail: int = 50) -> list[str]:
    if len(lines) <= head + tail:
        return lines
    return [*lines[:head], "... (middle lines omitted) ...", *lines[-tail:]]


def inspect_bytes(data: bytes, filename: str) -> InspectOut:
    """Extract spreadsheet headers/rows or PDF text lines from an uploaded sample."""
    name = Path(filename or "").name
    extension = Path(name).suffix.casefold()
    if len(data) > _MAX_INSPECT_BYTES:
        raise HTTPException(status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, "Sample files must be 25 MB or smaller.")
    if not data:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "The sample file is empty.")
    if extension == ".csv":
        if b"\x00" in data:
            raise HTTPException(status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, "The selected file is not a readable CSV.")
        try:
            text = data.decode("utf-8-sig")
        except UnicodeDecodeError:
            text = data.decode("cp1252")
        try:
            dialect = csv.Sniffer().sniff(text[:4096], delimiters=",;\t|")
        except csv.Error:
            dialect = csv.excel
        rows = [list(row) for row in csv.reader(io.StringIO(text), dialect)]
        header = next((row for row in rows[:30] if any(str(cell or "").strip() for cell in row)), [])
        return InspectOut(
            file_format="spreadsheet",
            columns=[str(value or "").strip() for value in header],
            sample_rows=[[str(cell or "")[:160] for cell in row] for row in rows[:5]],
            text_lines=[],
        )
    if extension in {".xls", ".xlsx"}:
        if extension == ".xls" and not data.startswith((b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1", b"PK\x03\x04")):
            raise HTTPException(status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, "The selected file is not a legacy Excel workbook.")
        if extension == ".xlsx" and not data.startswith(b"PK\x03\x04"):
            raise HTTPException(status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, "The selected file is not an XLSX workbook.")
        sheets = parsers._read_excel_sheets(data, name)
        rows = sheets[0][1] if sheets else []
        header = next((row for row in rows[:30] if any(str(cell or "").strip() for cell in row)), [])
        return InspectOut(
            file_format="spreadsheet",
            columns=[str(value or "").strip() for value in header],
            sample_rows=[[str(cell or "")[:160] for cell in row] for row in rows[:5]],
            text_lines=[],
        )
    if extension == ".pdf":
        if not data.startswith(b"%PDF"):
            raise HTTPException(status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, "The selected file is not a PDF.")
        columns: list[str] = []
        sample_rows: list[list[str]] = []
        try:
            import pdfplumber
        except ImportError as exc:
            raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "PDF text inspection is not available on this server.") from exc
        try:
            with pdfplumber.open(io.BytesIO(data)) as pdf:
                if len(pdf.pages) > _MAX_PDF_PAGES:
                    raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, f"PDFs may contain at most {_MAX_PDF_PAGES} pages.")
                text = "\n".join(page.extract_text() or "" for page in pdf.pages)
                for page in pdf.pages:
                    for table in page.extract_tables() or []:
                        if table and table[0]:
                            columns = [str(value or "").strip() for value in table[0]]
                            sample_rows = [
                                [str(cell or "")[:160] for cell in row]
                                for row in table[1:5]
                            ]
                            break
                    else:
                        continue
                    break
        except HTTPException:
            raise
        except Exception as exc:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Could not read the PDF. Check that it is not damaged or password-protected.") from exc
        if len(text) > _MAX_PDF_TEXT:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "The PDF contains too much text to inspect.")
        lines = [line.strip()[:240] for line in text.splitlines() if line.strip()]
        if not lines:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_ENTITY,
                "No selectable text was found. Scanned PDFs need OCR before they can use text-matching templates.",
            )
        return InspectOut(
            file_format="pdf",
            columns=columns,
            sample_rows=sample_rows,
            text_lines=_sample_text_lines(lines),
        )
    raise HTTPException(status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, "Choose a CSV, XLSX, or text-based PDF sample.")


async def inspect_upload(file: UploadFile) -> InspectOut:
    data = await file.read(_MAX_INSPECT_BYTES + 1)
    return inspect_bytes(data, file.filename or "")


@_router.get("", response_model=list[TemplateOut])
async def list_templates(
    kind: Literal["bank_statement", "invoice"] | None = None,
    ctx: CompanyContext = Depends(get_company_access),
):
    query = select(ImportTemplate).where(*_scope(ctx)).order_by(ImportTemplate.name)
    if kind:
        query = query.where(ImportTemplate.kind == kind)
    rows = (await ctx.session.execute(query)).scalars().all()
    return [_out(row) for row in rows]


@_router.post("/inspect", response_model=InspectOut)
async def inspect_sample(
    file: UploadFile = File(...),
    kind: Literal["bank_statement", "invoice"] = Form(default="invoice"),
    _: CompanyContext = Depends(get_company_upload_access),
):
    return await inspect_upload(file)


@_router.post("/inspect-document/{document_id}", response_model=InspectOut)
async def inspect_uploaded_document(
    document_id: uuid.UUID,
    ctx: CompanyContext = Depends(get_company_upload_access),
):
    """Inspect an already-uploaded Document Center file (or its OCR text) for template mapping."""
    doc = (
        await ctx.session.execute(
            select(Document).where(
                Document.id == document_id,
                Document.organization_id == ctx.company.organization_id,
                Document.company_id == ctx.company.id,
            )
        )
    ).scalar_one_or_none()
    if doc is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Document not found")

    ocr_pages = (doc.import_state or {}).get("_ocr_pages")
    if isinstance(ocr_pages, list) and ocr_pages:
        lines = [
            line.strip()[:240]
            for page in ocr_pages
            if isinstance(page, str)
            for line in page.splitlines()
            if line.strip()
        ]
        if lines:
            return InspectOut(
                file_format="pdf",
                columns=[],
                sample_rows=[],
                text_lines=_sample_text_lines(lines),
            )

    try:
        path = path_for(doc.storage_name)
    except DocumentError as exc:
        raise HTTPException(exc.status_code, exc.message) from exc
    if not path.is_file():
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Stored document file is missing.")
    if path.stat().st_size > _MAX_INSPECT_BYTES:
        raise HTTPException(status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, "Sample files must be 25 MB or smaller.")
    return inspect_bytes(path.read_bytes(), doc.filename)


async def _ensure_unique_template(
    ctx: CompanyContext,
    *,
    kind: str,
    file_format: str,
    clean_name: str,
    clean_mapping: dict[str, str],
    exclude_id: uuid.UUID | None = None,
) -> None:
    existing_templates = (
        await ctx.session.execute(
            select(ImportTemplate).where(
                *_scope(ctx),
                ImportTemplate.kind == kind,
            )
        )
    ).scalars().all()
    normalized_new = _normalized_mapping(clean_mapping)
    for existing in existing_templates:
        if exclude_id is not None and existing.id == exclude_id:
            continue
        if existing.name.strip().casefold() == clean_name.casefold():
            raise HTTPException(status.HTTP_409_CONFLICT, "A template with this name already exists for this import type.")
        if existing.file_format == file_format and _normalized_mapping(existing.mapping) == normalized_new:
            raise HTTPException(
                status.HTTP_409_CONFLICT,
                f"A template with this exact field mapping already exists ('{existing.name}').",
            )


@_router.post("", response_model=TemplateOut, status_code=status.HTTP_201_CREATED)
async def create_template(body: TemplateCreate, ctx: CompanyContext = Depends(get_company_access)):
    validate_mapping(body)
    org_id = ctx.company.organization_id
    clean_name = body.name.strip()
    clean_mapping = {key: value.strip() for key, value in body.mapping.items()}
    await _ensure_unique_template(
        ctx,
        kind=body.kind,
        file_format=body.file_format,
        clean_name=clean_name,
        clean_mapping=clean_mapping,
    )
    template = ImportTemplate(
        organization_id=org_id,
        company_id=ctx.company.id,
        created_by=ctx.user.user_id,
        name=clean_name,
        kind=body.kind,
        file_format=body.file_format,
        mapping=clean_mapping,
    )
    ctx.session.add(template)
    try:
        await ctx.session.commit()
    except IntegrityError as exc:
        await ctx.session.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, "A template with this name already exists for this import type.") from exc
    await ctx.session.refresh(template)
    return _out(template)


@_router.patch("/{template_id}", response_model=TemplateOut)
async def update_template(
    template_id: uuid.UUID,
    body: TemplateUpdate,
    ctx: CompanyContext = Depends(get_company_access),
):
    template = (
        await ctx.session.execute(
            select(ImportTemplate).where(*_scope(ctx), ImportTemplate.id == template_id)
        )
    ).scalar_one_or_none()
    if template is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Import template not found")
    clean_name = body.name.strip()
    clean_mapping = {key: value.strip() for key, value in body.mapping.items() if value.strip()}
    validate_mapping(
        TemplateCreate(
            name=clean_name,
            kind=template.kind,  # type: ignore[arg-type]
            file_format=template.file_format,  # type: ignore[arg-type]
            mapping=clean_mapping,
        )
    )
    await _ensure_unique_template(
        ctx,
        kind=template.kind,
        file_format=template.file_format,
        clean_name=clean_name,
        clean_mapping=clean_mapping,
        exclude_id=template.id,
    )
    template.name = clean_name
    template.mapping = clean_mapping
    try:
        await ctx.session.commit()
    except IntegrityError as exc:
        await ctx.session.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, "A template with this name already exists for this import type.") from exc
    await ctx.session.refresh(template)
    return _out(template)


@_router.delete("/{template_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_template(template_id: uuid.UUID, ctx: CompanyContext = Depends(get_company_access)):
    template = (
        await ctx.session.execute(
            select(ImportTemplate).where(*_scope(ctx), ImportTemplate.id == template_id)
        )
    ).scalar_one_or_none()
    if template is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Import template not found")
    await ctx.session.delete(template)
    await ctx.session.commit()


@_admin_router.get("/reviews", response_model=list[TemplateReviewOut])
async def list_template_reviews(
    review_status: Literal["pending", "approved", "rejected", "all"] = Query(default="pending"),
    _: CurrentUser = Depends(require_platform_admin),
    session: AsyncSession = Depends(get_session),
):
    query = (
        select(ImportTemplate, Organization.name, TallyCompany.name)
        .join(Organization, Organization.id == ImportTemplate.organization_id)
        .join(TallyCompany, TallyCompany.id == ImportTemplate.company_id)
        .where(ImportTemplate.successful_uses > REVIEW_AFTER_SUCCESSFUL_USES)
    )
    if review_status != "all":
        query = query.where(ImportTemplate.review_status == review_status)
    rows = (
        await session.execute(
            query.order_by(ImportTemplate.successful_uses.desc(), ImportTemplate.created_at.asc())
        )
    ).all()
    return [
        TemplateReviewOut(
            id=template.id,
            organization_id=template.organization_id,
            organization_name=organization_name,
            company_id=template.company_id,
            company_name=company_name,
            name=template.name,
            kind=template.kind,
            file_format=template.file_format,
            mapping=template.mapping,
            successful_uses=template.successful_uses,
            review_status=template.review_status,
            created_at=template.created_at,
            reviewed_at=template.reviewed_at,
            reviewed_by=template.reviewed_by,
            review_note=template.review_note,
        )
        for template, organization_name, company_name in rows
    ]


@_admin_router.patch("/reviews/{template_id}", response_model=TemplateReviewOut)
async def review_template(
    template_id: uuid.UUID,
    body: TemplateReviewUpdate,
    admin: CurrentUser = Depends(require_platform_admin),
    session: AsyncSession = Depends(get_session),
):
    template = await session.get(ImportTemplate, template_id)
    if template is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Import template not found")
    if template.successful_uses <= REVIEW_AFTER_SUCCESSFUL_USES:
        raise HTTPException(status.HTTP_409_CONFLICT, "This template has not reached the review threshold.")
    template.review_status = body.status
    template.reviewed_at = datetime.now(timezone.utc)
    template.reviewed_by = str(admin.id)
    template.review_note = body.note.strip() if body.note and body.note.strip() else None
    await session.commit()
    await session.refresh(template)
    organization_name, company_name = (
        await session.execute(
            select(Organization.name, TallyCompany.name)
            .join(TallyCompany, TallyCompany.id == template.company_id)
            .where(Organization.id == template.organization_id)
        )
    ).one()
    return TemplateReviewOut(
        id=template.id,
        organization_id=template.organization_id,
        organization_name=organization_name,
        company_id=template.company_id,
        company_name=company_name,
        name=template.name,
        kind=template.kind,
        file_format=template.file_format,
        mapping=template.mapping,
        successful_uses=template.successful_uses,
        review_status=template.review_status,
        created_at=template.created_at,
        reviewed_at=template.reviewed_at,
        reviewed_by=template.reviewed_by,
        review_note=template.review_note,
    )


router = _router
admin_router = _admin_router
