"""Document Center: stored files, voucher imports from XML / Excel / CSV / text PDFs, and report exports."""

import logging
import time
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any

from fastapi import HTTPException, UploadFile, status
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from app.core.config import get_settings
from app.core.dependencies import CompanyContext
from app.core.database import SessionLocal
from app.domains.documents import exports, parsers, storage
from app.domains.documents import schemas as s
from app.domains.documents.models import Document
from app.domains.import_templates import ImportTemplate, get_template, list_matching_templates, record_successful_use
from app.domains.documents.storage import DocumentError
from app.domains.companies.models import TallyCompany
from app.domains.jobs.models import SyncJob
from app.domains.jobs.service import run_command_job
from app.domains.shared.reads import base_payload, fetch_masters
from app.domains.unsupported_files import service as unsupported_files_service
from app.domains.vouchers.service import FAMILIES
from app.websocket.protocol import ACTION_VOUCHER_CREATE

LOCK_KEY = "_lock"
OCR_PAGES_KEY = "_ocr_pages"
OCR_REQUIRED_KEY = "_ocr_required"
LOCK_TTL = timedelta(minutes=10)
UPLOADED_KINDS = ("pdf", "invoice", "xml", "excel")
IMPORT_KINDS = ("xml", "excel")
logger = logging.getLogger(__name__)


def _out(d: Document) -> s.DocumentOut:
    import_state = d.import_state or {}
    return s.DocumentOut(
        id=d.id, kind=d.kind, filename=d.filename, content_type=d.content_type, size_bytes=d.size_bytes, sha256=d.sha256,
        note=d.note, meta=d.meta or {}, ocr_ready=bool(import_state.get(OCR_PAGES_KEY)),
        ocr_required=bool(import_state.get(OCR_REQUIRED_KEY, _is_invoice_image(d) or _is_pdf_import(d))),
        created_at=d.created_at, created_by=d.created_by,
    )


def _scope(ctx: CompanyContext):
    return Document.organization_id == ctx.company.organization_id, Document.company_id == ctx.company.id


async def _ensure_ocr_classification(ctx: CompanyContext, doc: Document) -> bool:
    state = dict(doc.import_state or {})
    if OCR_REQUIRED_KEY in state:
        return False
    ocr_required = _is_invoice_image(doc)
    if _is_pdf_import(doc):
        try:
            ocr_required = parsers.pdf_requires_ocr(file_path(doc).read_bytes())
        except DocumentError as exc:
            logger.warning("Could not classify existing PDF %s; offering OCR and deferring PDF validation: %s", doc.filename, exc)
            ocr_required = True
    state[OCR_REQUIRED_KEY] = ocr_required
    doc.import_state = state
    return True


async def cleanup_expired_documents(now: datetime | None = None) -> int:
    """Delete uploaded files and metadata older than the configured retention period."""
    settings = get_settings()
    cutoff = (now or datetime.now(timezone.utc)) - timedelta(hours=settings.documents_retention_hours)
    removed = 0
    async with SessionLocal() as session:
        documents = (await session.execute(
            select(Document)
            .where(Document.kind.in_(UPLOADED_KINDS), Document.created_at <= cutoff)
            .order_by(Document.created_at, Document.id)
            .limit(500)
            .with_for_update(skip_locked=True)
        )).scalars().all()
        for doc in documents:
            if _locked(doc.import_state or {}):
                continue
            try:
                storage.path_for(doc.storage_name).unlink(missing_ok=True)
            except OSError:
                logger.exception("Could not remove expired uploaded document %s from storage", doc.id)
                continue
            await session.delete(doc)
            removed += 1
        if removed:
            await session.commit()
    if removed:
        logger.info("Removed %s uploaded document(s) older than %s hours", removed, settings.documents_retention_hours)
    return removed


# ------------------------------------------------------------------ files

async def upload(ctx: CompanyContext, file: UploadFile, kind: str | None, note: str | None) -> s.DocumentOut:
    org_id, company_id, user_id = ctx.company.organization_id, ctx.company.id, ctx.user.user_id   # read before any rollback expires ctx.company
    stored = await storage.save_upload(file, kind)
    ocr_required = _is_invoice_image_name(stored.kind, stored.filename)
    if _is_pdf_name(stored.kind, stored.filename):
        try:
            ocr_required = parsers.pdf_requires_ocr(storage.path_for(stored.storage_name).read_bytes())
        except DocumentError as exc:
            logger.warning("Could not classify uploaded PDF %s; offering OCR and deferring PDF validation: %s", stored.filename, exc)
            ocr_required = True
    doc = Document(
        organization_id=org_id, company_id=company_id, created_by=user_id, kind=stored.kind,
        filename=stored.filename, content_type=stored.content_type, size_bytes=stored.size, sha256=stored.sha256,
        storage_name=stored.storage_name, note=(note or None) and note.strip()[:1000], meta={},
        import_state={OCR_REQUIRED_KEY: ocr_required},
    )
    ctx.session.add(doc)
    try:
        await ctx.session.commit()
    except IntegrityError:
        await ctx.session.rollback()
        storage.delete_file(stored.storage_name)
        existing = (await ctx.session.execute(select(Document).where(
            Document.organization_id == org_id, Document.company_id == company_id, Document.kind == stored.kind, Document.sha256 == stored.sha256))).scalar_one_or_none()
        raise DocumentError(409, f"This file was already uploaded as a {stored.kind} document (id {existing.id if existing else 'unknown'}).")
    await ctx.session.refresh(doc)
    return _out(doc)


async def save_ocr_pages(ctx: CompanyContext, doc_id: uuid.UUID, pages: list[str]) -> s.DocumentOut:
    doc = await get_document(ctx, doc_id)
    if not _is_ocr_import(doc):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "OCR is only needed for images and image-based PDFs.")
    if _locked(doc.import_state or {}):
        raise HTTPException(status.HTTP_409_CONFLICT, "OCR text cannot be changed while vouchers are being posted.")
    if any(entry.get("status") in {"QUEUED", "SENT", "ACCEPTED", "SUCCEEDED", "UNCERTAIN"} for key, entry in (doc.import_state or {}).items() if key != LOCK_KEY and isinstance(entry, dict)):
        raise HTTPException(status.HTTP_409_CONFLICT, "OCR text cannot be changed after voucher posting has started.")
    state = dict(doc.import_state or {})
    state[OCR_PAGES_KEY] = pages
    doc.import_state = state
    await ctx.session.commit()
    await ctx.session.refresh(doc)
    return _out(doc)


async def list_documents(
    ctx: CompanyContext, *, kind: str | None, extension: str | None, search: str | None, limit: int, offset: int
) -> s.DocumentPage:
    where = list(_scope(ctx))
    counts = dict((await ctx.session.execute(select(Document.kind, func.count()).where(*where).group_by(Document.kind))).all())
    if kind:
        where.append(Document.kind == kind)
    if extension:
        where.append(func.lower(Document.filename).endswith(f".{extension}"))
    if search:
        where.append(func.lower(Document.filename).contains(search.strip().lower(), autoescape=True))
    total = (await ctx.session.execute(select(func.count()).select_from(Document).where(*where))).scalar_one()
    rows = (await ctx.session.execute(select(Document).where(*where).order_by(Document.created_at.desc(), Document.id).limit(limit).offset(offset))).scalars().all()
    classification_changed = False
    for doc in rows:
        classification_changed = await _ensure_ocr_classification(ctx, doc) or classification_changed
    if classification_changed:
        await ctx.session.commit()
    return s.DocumentPage(items=[_out(d) for d in rows], total=total, limit=limit, offset=offset, counts_by_kind=counts)


async def get_document(ctx: CompanyContext, doc_id: uuid.UUID) -> Document:
    doc = (await ctx.session.execute(select(Document).where(*_scope(ctx), Document.id == doc_id))).scalar_one_or_none()
    if doc is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Document not found")   # same answer for "not yours" and "does not exist"
    if await _ensure_ocr_classification(ctx, doc):
        await ctx.session.commit()
    return doc


async def delete_document(ctx: CompanyContext, doc_id: uuid.UUID) -> None:
    doc = await get_document(ctx, doc_id)
    if (doc.import_state or {}).get(LOCK_KEY):
        raise HTTPException(status.HTTP_409_CONFLICT, "Vouchers from this document are being posted right now.")
    storage.delete_file(doc.storage_name)
    await ctx.session.delete(doc)
    await ctx.session.commit()


async def update_document(ctx: CompanyContext, doc_id: uuid.UUID, changes: dict[str, Any]) -> s.DocumentOut:
    doc = await get_document(ctx, doc_id)
    if (doc.import_state or {}).get(LOCK_KEY):
        raise HTTPException(status.HTTP_409_CONFLICT, "Document metadata cannot be edited while its vouchers are being posted.")
    if "filename" in changes:
        filename = storage.clean_filename(changes["filename"])
        if Path(filename).suffix.casefold() != Path(doc.filename).suffix.casefold():
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "A document's file extension cannot be changed.")
        if not Path(filename).stem.strip():
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "A filename is required.")
        doc.filename = filename
    if "note" in changes:
        doc.note = (changes["note"] or "").strip()[:1000] or None
    metadata = dict(doc.meta or {})
    if "category" in changes:
        category = (changes["category"] or "").strip()
        if category:
            metadata["category"] = category
        else:
            metadata.pop("category", None)
    if "tags" in changes:
        tags = list(dict.fromkeys(tag.strip() for tag in (changes["tags"] or []) if tag.strip()))
        if any(len(tag) > 50 for tag in tags):
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Each document tag must be 50 characters or fewer.")
        if tags:
            metadata["tags"] = tags
        else:
            metadata.pop("tags", None)
    doc.meta = metadata
    await ctx.session.commit()
    await ctx.session.refresh(doc)
    return _out(doc)


def file_path(doc: Document) -> Path:
    path = storage.path_for(doc.storage_name)
    if not path.exists():
        raise HTTPException(status.HTTP_410_GONE, "The stored file is no longer available")
    return path


# ------------------------------------------------------------------ imports (XML / Excel / CSV / text PDF -> vouchers)

def _is_pdf_import(doc: Document) -> bool:
    return _is_pdf_name(doc.kind, doc.filename)


def _is_invoice_image(doc: Document) -> bool:
    return _is_invoice_image_name(doc.kind, doc.filename)


def _is_pdf_name(kind: str, filename: str) -> bool:
    return kind in {"pdf", "invoice"} and Path(filename).suffix.casefold() == ".pdf"


def _is_invoice_image_name(kind: str, filename: str) -> bool:
    return kind == "invoice" and Path(filename).suffix.casefold() in {".png", ".jpg", ".jpeg", ".webp"}


def _is_ocr_import(doc: Document) -> bool:
    state = doc.import_state or {}
    return bool(state.get(OCR_REQUIRED_KEY, _is_invoice_image(doc) or _is_pdf_import(doc)))


def _is_invoice_spreadsheet(doc: Document) -> bool:
    return doc.kind == "invoice" and Path(doc.filename).suffix.casefold() in {".csv", ".xls", ".xlsx"}


def _parse(
    doc: Document,
    voucher_type: str | None,
    sales_party_ledger: str | None = None,
    target_company_gstin: str | None = None,
    template: ImportTemplate | None = None,
) -> parsers.Parsed:
    ocr_pages = (doc.import_state or {}).get(OCR_PAGES_KEY)
    if _is_ocr_import(doc) and isinstance(ocr_pages, list) and ocr_pages:
        if template is not None:
            if template.file_format != "pdf":
                raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "This custom import template does not match the selected image or PDF.")
            return parsers.parse_invoice_pdf_template_pages(ocr_pages, template.mapping, doc.sha256[:8], voucher_type)
        return parsers.parse_invoice_pdf_pages(ocr_pages, doc.sha256[:8], target_company_gstin, voucher_type)
    if template is not None:
        extension = Path(doc.filename).suffix.casefold()
        if template.file_format == "pdf" and extension == ".pdf":
            return parsers.parse_invoice_pdf_template(file_path(doc).read_bytes(), template.mapping, doc.sha256[:8], voucher_type)
        if template.file_format == "spreadsheet" and extension in {".csv", ".xls", ".xlsx"}:
            return parsers.parse_sheet(
                file_path(doc).read_bytes(), doc.filename, voucher_type, doc.sha256[:8],
                sales_party_ledger, column_mapping=template.mapping,
            )
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "This custom import template does not match the selected file format.")
    if _is_pdf_import(doc):
        return parsers.parse_invoice_pdf(
            file_path(doc).read_bytes(), doc.sha256[:8], target_company_gstin, voucher_type,
        )
    if _is_invoice_image(doc):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Run page-by-page OCR and review the recognized text before importing this invoice image.")
    if _is_invoice_spreadsheet(doc):
        return parsers.parse_sheet(
            file_path(doc).read_bytes(), doc.filename, (voucher_type or "").strip() or None,
            doc.sha256[:8], sales_party_ledger, import_gst_return=True,
        )
    if doc.kind not in IMPORT_KINDS:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            "Only XML, Excel/CSV, and text-based PDF invoices can be imported as vouchers. Scanned PDFs and images are not supported.",
        )
    data = file_path(doc).read_bytes()
    hint = doc.sha256[:8]
    if doc.kind == "xml":
        return parsers.parse_tally_xml(data, hint)
    return parsers.parse_sheet(data, doc.filename, (voucher_type or "").strip() or None, hint, sales_party_ledger)


def _voucher_out(d: parsers.Draft, posting: dict | None) -> s.ImportVoucher:
    return s.ImportVoucher(
        index=d.index, voucher_type=d.voucher_type, date=d.date, reference=d.reference, narration=d.narration, party=d.party, total=d.debit,
        supplier_reference=d.supplier_reference, gstin=d.gstin, place_of_supply=d.place_of_supply,
        original_reference=d.original_reference, original_date=d.original_date,
        source_company_name=d.source_company_name, source_company_gstin=d.source_company_gstin,
        seller_name=d.seller_name, seller_gstin=d.seller_gstin,
        buyer_name=d.buyer_name, buyer_gstin=d.buyer_gstin,
        requires_party_ledger=d.requires_party_ledger,
        invoice_total=d.invoice_total,
        lines=[s.ImportLine(ledger=l.ledger, amount=l.amount, side="Dr" if l.is_debit else "Cr", is_party=l.is_party) for l in d.lines],
        inventory=[
            s.ImportInventory(
                stock_item=line.stock_item, quantity=line.quantity, unit=line.unit, rate=line.rate, amount=line.amount,
                direction=line.direction, hsn_code=line.hsn_code, gst_rate=line.gst_rate,
                product_code=line.product_code,
                additional_description=line.additional_description,
            )
            for line in d.inventory
        ],
        errors=list(d.errors), posting=s.PostingState(**posting) if posting else None,
    )


def _apply_voucher_edits(vouchers: list[parsers.Draft], edits: list[s.ImportVoucherEdit] | None) -> None:
    if not edits:
        return
    by_index = {voucher.index: voucher for voucher in vouchers}
    if len({edit.index for edit in edits}) != len(edits):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "A voucher can only be edited once per request.")
    if any(edit.index not in by_index for edit in edits):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "An edited voucher does not belong to this import preview.")

    validation_prefixes = (
        "Voucher type is missing.",
        "Date is missing or not understood.",
        "A voucher needs at least two ledger lines.",
        "A voucher can have at most ",
        "A line has no ledger name.",
        "Line amounts must be positive with at most 2 decimals.",
        "A voucher can have only one party ledger line.",
        "Stock item lines need an item name, positive quantity and amount, and a non-negative rate.",
    )
    for edit in edits:
        draft = by_index[edit.index]
        previous_party = draft.party
        old_lines = draft.lines
        old_inventory = draft.inventory
        draft.voucher_type = edit.voucher_type.strip()
        draft.date = edit.date
        draft.reference = edit.reference.strip()
        draft.narration = edit.narration.strip()
        draft.party = edit.party.strip()
        draft.supplier_reference = edit.supplier_reference.strip() if edit.supplier_reference else None
        draft.gstin = edit.gstin.strip()
        draft.place_of_supply = edit.place_of_supply.strip()
        draft.invoice_total = edit.invoice_total
        if "seller_name" in edit.model_fields_set:
            draft.seller_name = edit.seller_name.strip()
        if "buyer_name" in edit.model_fields_set:
            draft.buyer_name = edit.buyer_name.strip()
        draft.lines = [
            parsers.Line(
                ledger=line.ledger.strip(),
                amount=line.amount,
                is_debit=line.side == "Dr",
                is_party=line.is_party,
                bill_ref=old_lines[index].bill_ref if index < len(old_lines) else None,
                ledger_candidates=(
                    old_lines[index].ledger_candidates
                    if index < len(old_lines) and line.ledger.strip().casefold() == old_lines[index].ledger.casefold()
                    else None
                ),
                is_inventory_accounting=(
                    old_lines[index].is_inventory_accounting if index < len(old_lines) else False
                ),
            )
            for index, line in enumerate(edit.lines)
        ]
        party_line = next((line for line in draft.lines if line.is_party), None)
        original_party_line = next((line for line in old_lines if line.is_party), None)
        if party_line and edit.party != previous_party:
            party_line.ledger = edit.party
            party_line.ledger_candidates = None
        elif party_line and original_party_line and party_line.ledger != original_party_line.ledger:
            draft.party = party_line.ledger
        elif not party_line and draft.party and draft.invoice_total and draft.invoice_total > 0:
            is_purchase = draft.voucher_type.casefold() in {"purchase", "credit note"}
            draft.lines.append(parsers.Line(draft.party, draft.invoice_total, not is_purchase, is_party=True))
        draft.inventory = [
            parsers.InventoryLine(
                stock_item=item.stock_item.strip(),
                quantity=item.quantity,
                unit=item.unit.strip(),
                rate=item.rate,
                amount=item.amount,
                direction=item.direction,
                hsn_code=item.hsn_code.strip(),
                product_code=item.product_code.strip(),
                gst_rate=item.gst_rate,
                additional_description=item.additional_description.strip(),
                accounting_ledger=old_inventory[index].accounting_ledger if index < len(old_inventory) else None,
                accounting_ledger_candidates=(
                    old_inventory[index].accounting_ledger_candidates if index < len(old_inventory) else None
                ),
            )
            for index, item in enumerate(edit.inventory)
        ]
        draft.errors = [
            error for error in draft.errors
            if not error.startswith(validation_prefixes)
            and not (error.startswith("Debit ") and " does not equal credit " in error)
            and not (draft.party and error == "Could not read the invoice party name.")
        ]
        parsers.validate(draft)


def _apply_ledger_mappings(vouchers: list[parsers.Draft], mappings: dict[str, str] | None) -> None:
    if not mappings:
        return
    by_source = {source.strip().casefold(): target.strip() for source, target in mappings.items()}

    def mapped(name: str | None) -> str | None:
        if not name:
            return None
        return by_source.get(name.strip().casefold())

    def mapped_candidate(candidates: tuple[str, ...] | None) -> str | None:
        for candidate in candidates or ():
            target = mapped(candidate)
            if target:
                return target
        return None

    for draft in vouchers:
        draft.party = mapped(draft.party) or draft.party
        for line in draft.lines:
            target = mapped_candidate(line.ledger_candidates) or mapped(line.ledger)
            if target:
                line.ledger = target
                line.ledger_candidates = None
        for line in draft.inventory:
            target = mapped(line.accounting_ledger) or mapped_candidate(line.accounting_ledger_candidates)
            if target:
                line.accounting_ledger = target
                line.accounting_ledger_candidates = None


def _apply_inventory_master_mappings(
    vouchers: list[parsers.Draft],
    stock_item_mappings: dict[str, str] | None,
    unit_mappings: dict[str, str] | None,
) -> None:
    stock_items = {
        source.strip().casefold(): target.strip()
        for source, target in (stock_item_mappings or {}).items()
    }
    units = {
        source.strip().casefold(): target.strip()
        for source, target in (unit_mappings or {}).items()
    }
    for draft in vouchers:
        for line in draft.inventory:
            line.stock_item = stock_items.get(line.stock_item.strip().casefold(), line.stock_item)
            line.unit = units.get(line.unit.strip().casefold(), line.unit)


def _apply_voucher_type_mappings(vouchers: list[parsers.Draft], mappings: dict[str, str] | None) -> None:
    by_source = {
        source.strip().casefold(): target.strip()
        for source, target in (mappings or {}).items()
    }
    for draft in vouchers:
        draft.voucher_type = by_source.get(draft.voucher_type.strip().casefold(), draft.voucher_type)


_TALLY_MASTERS_CACHE_TTL_SECONDS = 30.0
_tally_masters_cache: dict[tuple[str, str], tuple[float, list[dict[str, str]]]] = {}


def invalidate_tally_masters_cache(company_id: str | uuid.UUID, kind: str | None = None) -> None:
    key_prefix = str(company_id)
    if kind is None:
        for k in [k for k in _tally_masters_cache if k[0] == key_prefix]:
            _tally_masters_cache.pop(k, None)
    else:
        _tally_masters_cache.pop((key_prefix, kind), None)


async def _cached_fetch_masters(ctx: CompanyContext, kind: str) -> list[dict[str, str]]:
    cache_key = (str(ctx.company.id), kind)
    now = time.monotonic()
    hit = _tally_masters_cache.get(cache_key)
    if hit and (now - hit[0]) < _TALLY_MASTERS_CACHE_TTL_SECONDS:
        return hit[1]
    rows = await fetch_masters(ctx, kind)
    _tally_masters_cache[cache_key] = (time.monotonic(), rows)
    return rows


async def _tally_names(
    ctx: CompanyContext, *, include_stock_items: bool = False
) -> tuple[dict[str, str], dict[str, str], dict[str, str], dict[str, str], dict[str, str]]:
    """(ledgers, voucher types, stock items, units, stock-item base units) keyed by casefolded name."""
    ledgers = {r["name"].casefold(): r["name"] for r in await _cached_fetch_masters(ctx, "ledger")}
    types = {r["name"].casefold(): r["name"] for r in await _cached_fetch_masters(ctx, "voucher_type")}
    stock_items: dict[str, str] = {}
    stock_item_units: dict[str, str] = {}
    units: dict[str, str] = {}
    if include_stock_items:
        stock_rows = await _cached_fetch_masters(ctx, "stock_item")
        stock_items = {r["name"].casefold(): r["name"] for r in stock_rows}
        stock_item_units = {
            r["name"].casefold(): r.get("baseunits", "").strip()
            for r in stock_rows
            if r.get("baseunits", "").strip()
        }
        units = {r["name"].casefold(): r["name"] for r in await _cached_fetch_masters(ctx, "unit")}
    for builtin in FAMILIES.values():      # Tally's built-in types always exist; do not depend on how a given Tally lists them
        types.setdefault(builtin.casefold(), builtin)
    return ledgers, types, stock_items, units, stock_item_units


def _check_against_tally(
    d: parsers.Draft,
    ledgers: dict[str, str],
    types: dict[str, str],
    stock_items: dict[str, str] | None = None,
    units: dict[str, str] | None = None,
    stock_item_units: dict[str, str] | None = None,
) -> None:
    if d.voucher_type and d.voucher_type.casefold() not in types:
        d.errors.append(f"Voucher type '{d.voucher_type}' does not exist in Tally.")
    for line in d.lines:
        if line.ledger_candidates:
            match = next((ledgers[name.casefold()] for name in line.ledger_candidates if name.casefold() in ledgers), None)
            if match:
                line.ledger = match
            else:
                choices = " or ".join(f"'{name}'" for name in line.ledger_candidates)
                d.errors.append(f"No default ledger matched {choices} in Tally; create one of these ledgers or rename an existing ledger.")
        elif line.ledger and line.ledger.casefold() in ledgers:
            line.ledger = ledgers[line.ledger.casefold()]
        elif line.ledger:
            d.errors.append(f"Ledger '{line.ledger}' does not exist in Tally.")
    for line in d.inventory:
        match = (stock_items or {}).get(line.stock_item.casefold())
        if match:
            line.stock_item = match
        else:
            d.errors.append(f"Stock item '{line.stock_item}' does not exist in Tally.")
        if line.unit:
            if units is not None:
                unit_match = units.get(line.unit.casefold())
                if unit_match:
                    line.unit = unit_match
                else:
                    d.errors.append(f"Unit '{line.unit}' does not exist in Tally.")
        elif match and stock_item_units:
            base_unit = stock_item_units.get(match.casefold(), "")
            if base_unit:
                line.unit = units.get(base_unit.casefold(), base_unit) if units is not None else base_unit
        if line.accounting_ledger:
            accounting_ledger = ledgers.get(line.accounting_ledger.casefold())
            if accounting_ledger:
                line.accounting_ledger = accounting_ledger
            else:
                d.errors.append(f"Ledger '{line.accounting_ledger}' does not exist in Tally.")
        elif line.accounting_ledger_candidates:
            accounting_ledger = next(
                (ledgers[name.casefold()] for name in line.accounting_ledger_candidates if name.casefold() in ledgers),
                None,
            )
            if accounting_ledger:
                line.accounting_ledger = accounting_ledger
            else:
                choices = " or ".join(f"'{name}'" for name in line.accounting_ledger_candidates)
                d.errors.append(f"No default ledger matched {choices} for the stock item accounting allocation.")


def _source_companies(vouchers: list[parsers.Draft]) -> list[s.ImportSourceCompany]:
    found: dict[str, s.ImportSourceCompany] = {}
    for voucher in vouchers:
        if not (voucher.source_company_name or voucher.source_company_gstin):
            continue
        key = voucher.source_company_gstin.casefold() or voucher.source_company_name.casefold()
        found.setdefault(key, s.ImportSourceCompany(name=voucher.source_company_name, gstin=voucher.source_company_gstin))
    return list(found.values())


def _for_source(vouchers: list[parsers.Draft], source_company_gstin: str | None) -> list[parsers.Draft]:
    if source_company_gstin is None:
        return vouchers
    key = source_company_gstin.strip().casefold()
    return [voucher for voucher in vouchers if voucher.source_company_gstin.casefold() == key]


async def _refresh_posting_states(ctx: CompanyContext, state: dict[str, Any]) -> bool:
    job_indexes: dict[uuid.UUID, str] = {}
    for index, posting in state.items():
        if index == LOCK_KEY or not isinstance(posting, dict):
            continue
        raw_job_id = posting.get("job_id")
        if not isinstance(raw_job_id, str):
            continue
        try:
            job_indexes[uuid.UUID(raw_job_id)] = index
        except ValueError:
            continue
    if not job_indexes:
        return False

    jobs = (await ctx.session.execute(
        select(SyncJob).where(
            SyncJob.id.in_(job_indexes),
            SyncJob.organization_id == ctx.company.organization_id,
            SyncJob.action == ACTION_VOUCHER_CREATE,
        )
    )).scalars().all()
    changed = False
    for job in jobs:
        posting = state[job_indexes[job.id]]
        if job.status not in {"QUEUED", "SENT", "ACCEPTED", "SUCCEEDED", "FAILED", "UNCERTAIN"}:
            continue
        if posting.get("status") != job.status or posting.get("error") != job.error:
            state[job_indexes[job.id]] = {
                **posting,
                "status": job.status,
                "error": job.error,
            }
            changed = True
    return changed


async def _record_completed_template_use(ctx: CompanyContext, doc_id: uuid.UUID, state: dict[str, Any]) -> bool:
    recorded = False
    template_ids = {
        posting.get("template_id")
        for posting in state.values()
        if isinstance(posting, dict) and posting.get("status") == "SUCCEEDED" and posting.get("template_id")
    }
    for raw_template_id in template_ids:
        try:
            template_id = uuid.UUID(raw_template_id)
        except (ValueError, TypeError):
            continue
        recorded = await record_successful_use(
            ctx.session, template_id, "document_import", doc_id
        ) or recorded
    return recorded


async def _target_context(ctx: CompanyContext, target_company_id: uuid.UUID | None) -> CompanyContext:
    if target_company_id is None or target_company_id == ctx.company.id:
        return ctx
    target = await ctx.session.get(TallyCompany, target_company_id)
    if target is None or target.organization_id != ctx.company.organization_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Target Tally company not found")
    if target.connector_id != ctx.connector_id:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "The target company must be discovered through the same online connector as this document.")
    return CompanyContext(user=ctx.user, company=target, connector_id=ctx.connector_id, session=ctx.session)


_OCR_PENDING_DETAIL = "Run page-by-page OCR and review the recognized text before importing this invoice image."


async def _record_unsupported_document(ctx: CompanyContext, doc: Document, error_message: str) -> None:
    source = (
        "invoice"
        if (_is_pdf_import(doc) or _is_invoice_image(doc) or _is_invoice_spreadsheet(doc) or doc.kind == "invoice")
        else "document_import"
    )
    try:
        await unsupported_files_service.record_from_path(
            source=source,
            organization_id=doc.organization_id,
            company_id=doc.company_id,
            reported_by=str(ctx.user.user_id),
            filename=doc.filename,
            source_path=file_path(doc),
            error_message=error_message,
            content_type=doc.content_type,
        )
    except Exception:
        logger.warning("Failed to record unsupported document %s", doc.id, exc_info=True)


def _template_format_for_document(doc: Document) -> str | None:
    if doc.kind == "xml":
        return None
    ocr_pages = (doc.import_state or {}).get(OCR_PAGES_KEY)
    if _is_ocr_import(doc) and isinstance(ocr_pages, list) and ocr_pages:
        return "pdf"
    extension = Path(doc.filename).suffix.casefold()
    if extension == ".pdf":
        return "pdf"
    if extension in {".csv", ".xls", ".xlsx"}:
        return "spreadsheet"
    return None


async def _try_saved_templates(
    ctx: CompanyContext,
    doc: Document,
    voucher_type: str | None,
    sales_party_ledger: str | None,
    target_company_gstin: str | None,
) -> tuple[parsers.Parsed, ImportTemplate] | None:
    file_format = _template_format_for_document(doc)
    if file_format is None:
        return None
    candidates = await list_matching_templates(ctx.session, ctx, "invoice", file_format)
    if not candidates:
        return None

    matches: list[tuple[tuple[int, int, int], parsers.Parsed, ImportTemplate]] = []
    for candidate in candidates:
        try:
            parsed = _parse(doc, voucher_type, sales_party_ledger, target_company_gstin, candidate)
        except (DocumentError, HTTPException):
            continue
        if not parsed.vouchers:
            continue
        if file_format == "pdf" and any(
            "Could not find a value after the configured PDF label" in err
            for draft in parsed.vouchers
            for err in draft.errors
        ):
            continue
        error_count = sum(len(draft.errors) for draft in parsed.vouchers)
        rank = (error_count, -len(candidate.mapping), -candidate.successful_uses)
        matches.append((rank, parsed, candidate))

    if not matches:
        return None
    matches.sort(key=lambda item: item[0])
    _, best_parsed, best_template = matches[0]
    notice = f"Automatically applied saved format '{best_template.name}'."
    if notice not in best_parsed.warnings:
        best_parsed.warnings.insert(0, notice)
    return best_parsed, best_template


async def _parse_or_record(
    ctx: CompanyContext,
    doc: Document,
    voucher_type: str | None,
    sales_party_ledger: str | None = None,
    target_company_gstin: str | None = None,
    template: ImportTemplate | None = None,
) -> tuple[parsers.Parsed, ImportTemplate | None]:
    try:
        parsed = _parse(doc, voucher_type, sales_party_ledger, target_company_gstin, template)
    except (DocumentError, HTTPException) as exc:
        detail = str(getattr(exc, "detail", "") or exc)
        if template is None and detail != _OCR_PENDING_DETAIL:
            matched = await _try_saved_templates(ctx, doc, voucher_type, sales_party_ledger, target_company_gstin)
            if matched is not None:
                return matched
        if detail != _OCR_PENDING_DETAIL:
            await _record_unsupported_document(ctx, doc, detail)
        raise
    if not parsed.vouchers:
        if template is None:
            matched = await _try_saved_templates(ctx, doc, voucher_type, sales_party_ledger, target_company_gstin)
            if matched is not None:
                return matched
        await _record_unsupported_document(ctx, doc, "No vouchers could be parsed from this document.")
    elif template is None and any(v.errors for v in parsed.vouchers):
        matched = await _try_saved_templates(ctx, doc, voucher_type, sales_party_ledger, target_company_gstin)
        if matched is not None:
            matched_parsed, _ = matched
            builtin_errors = sum(len(v.errors) for v in parsed.vouchers)
            matched_errors = sum(len(v.errors) for v in matched_parsed.vouchers)
            if matched_errors < builtin_errors:
                return matched
    return parsed, template


async def preview_import(
    ctx: CompanyContext,
    doc_id: uuid.UUID,
    voucher_type: str | None,
    check_tally: bool,
    target_company_id: uuid.UUID | None = None,
    source_company_gstin: str | None = None,
    sales_party_ledger: str | None = None,
    template_id: uuid.UUID | None = None,
    voucher_edits: list[s.ImportVoucherEdit] | None = None,
    ledger_mappings: dict[str, str] | None = None,
    stock_item_mappings: dict[str, str] | None = None,
    unit_mappings: dict[str, str] | None = None,
    voucher_type_mappings: dict[str, str] | None = None,
) -> s.ImportPreview:
    doc = await get_document(ctx, doc_id)
    template = await get_template(ctx.session, ctx, template_id, "invoice") if template_id else None
    target_ctx = await _target_context(ctx, target_company_id) if (_is_ocr_import(doc) or check_tally) else ctx
    parsed, _ = await _parse_or_record(ctx, doc, voucher_type, sales_party_ledger, target_ctx.company.gstin, template)
    _apply_voucher_edits(parsed.vouchers, voucher_edits)
    _apply_ledger_mappings(parsed.vouchers, ledger_mappings)
    _apply_inventory_master_mappings(parsed.vouchers, stock_item_mappings, unit_mappings)
    _apply_voucher_type_mappings(parsed.vouchers, voucher_type_mappings)
    sources = _source_companies(parsed.vouchers)
    vouchers_to_show = _for_source(parsed.vouchers, source_company_gstin)
    if check_tally:
        need_stock_items = any(d.inventory for d in vouchers_to_show)
        ledgers, types, stock_items, units, stock_item_units = await _tally_names(
            target_ctx, include_stock_items=need_stock_items
        )
        for d in vouchers_to_show:
            _check_against_tally(d, ledgers, types, stock_items, units, stock_item_units)
    state = {k: v for k, v in (doc.import_state or {}).items() if k not in {LOCK_KEY, OCR_PAGES_KEY}}
    states_changed = await _refresh_posting_states(ctx, state)
    if states_changed:
        persisted = dict(doc.import_state or {})
        persisted.update(state)
        doc.import_state = persisted
    usage_recorded = await _record_completed_template_use(ctx, doc.id, state)
    if states_changed or usage_recorded:
        await ctx.session.commit()
    vouchers = [_voucher_out(d, state.get(str(d.index))) for d in vouchers_to_show]
    return s.ImportPreview(
        document_id=doc.id, kind=doc.kind, vouchers=vouchers, valid_count=sum(1 for v in vouchers if not v.errors),
        error_count=sum(1 for v in vouchers if v.errors), posted_count=sum(1 for v in vouchers if v.posting and v.posting.status == "SUCCEEDED"),
        warnings=parsed.warnings, checked_against_tally=check_tally, source_companies=sources,
    )


def _locked(state: dict) -> bool:
    raw = state.get(LOCK_KEY)
    if not raw:
        return False
    try:
        return datetime.fromisoformat(raw) > datetime.now(timezone.utc) - LOCK_TTL
    except ValueError:
        return False


async def post_import(ctx: CompanyContext, doc_id: uuid.UUID, body: s.ImportPostRequest) -> s.ImportPostResult:
    doc = await get_document(ctx, doc_id)
    template = await get_template(ctx.session, ctx, body.template_id, "invoice") if body.template_id else None
    target_ctx = await _target_context(ctx, body.target_company_id)
    parsed, active_template = await _parse_or_record(ctx, doc, body.voucher_type, body.sales_party_ledger, target_ctx.company.gstin, template)
    _apply_voucher_edits(parsed.vouchers, body.vouchers)
    _apply_ledger_mappings(parsed.vouchers, body.ledger_mappings)
    _apply_inventory_master_mappings(parsed.vouchers, body.stock_item_mappings, body.unit_mappings)
    _apply_voucher_type_mappings(parsed.vouchers, body.voucher_type_mappings)
    sources = _source_companies(parsed.vouchers)
    if sources and not body.source_company_gstin:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Choose which business section to import.")
    if sources and body.target_company_id is None:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Choose an existing Tally company for this business section.")
    selected_vouchers = _for_source(parsed.vouchers, body.source_company_gstin)
    if body.source_company_gstin and not selected_vouchers:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "No invoice rows match the selected source business.")
    state: dict[str, Any] = dict(doc.import_state or {})
    if _locked(state):
        raise HTTPException(status.HTTP_409_CONFLICT, "Posting for this document is already in progress.")
    if await _refresh_posting_states(ctx, state):
        doc.import_state = dict(state)
        await ctx.session.commit()

    # Tally's own spelling of ledgers and voucher types; this read also fails fast (503) when the connector is offline.
    need_stock_items = any(d.inventory for d in selected_vouchers)
    ledgers, types, stock_items, units, stock_item_units = await _tally_names(
        target_ctx, include_stock_items=need_stock_items
    )
    for d in selected_vouchers:
        _check_against_tally(d, ledgers, types, stock_items, units, stock_item_units)

    in_flight = {"QUEUED", "SENT", "ACCEPTED"}

    def settled(i: int) -> bool:           # Never resend a possible in-flight or uncertain voucher.
        return state.get(str(i), {}).get("status") in in_flight | {"SUCCEEDED", "UNCERTAIN"}

    todo = [d for d in selected_vouchers if not settled(d.index)]
    if not todo:
        statuses = {state.get(str(d.index), {}).get("status") for d in selected_vouchers}
        if "UNCERTAIN" in statuses:
            raise HTTPException(
                status.HTTP_409_CONFLICT,
                "A voucher's Tally result is still uncertain. Wait for reconciliation in Jobs & Activity before retrying.",
            )
        if statuses & in_flight:
            raise HTTPException(
                status.HTTP_409_CONFLICT,
                "Voucher posting is still in progress. Check Jobs & Activity before retrying.",
            )
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "All vouchers from this document are already confirmed as posted to Tally.",
        )
    batch = todo[: body.limit]

    state[LOCK_KEY] = datetime.now(timezone.utc).isoformat()
    doc.import_state = dict(state)
    await ctx.session.commit()
    attempted: list[tuple[parsers.Draft, dict]] = []
    try:
        for d in batch:
            if d.errors:
                result = {"status": "SKIPPED", "job_id": None, "error": "; ".join(d.errors)}
            else:
                default_party_bill_ref = (
                    d.supplier_reference
                    if d.voucher_type.casefold() == "purchase"
                    else d.reference if d.voucher_type.casefold() == "sales" else None
                )
                default_party_bill_ref = default_party_bill_ref.strip() if default_party_bill_ref else None
                payload = {
                    **base_payload(ctx),
                    "voucher_type": types[d.voucher_type.casefold()],
                    "date": d.date.isoformat(),
                    "reference": d.reference,
                    "voucher_number": d.reference if not d.supplier_reference else None,
                    "supplier_reference": d.supplier_reference,
                    "narration": d.narration,
                    "auto_number": body.auto_number or bool(d.supplier_reference),
                    "lines": [
                        {"ledger": ledgers[l.ledger.casefold()], "amount": format(l.amount, "f"), "is_debit": l.is_debit,
                         "is_party": l.is_party,
                         "bill_ref": l.bill_ref or (default_party_bill_ref if l.is_party else None),
                         "is_inventory_accounting": l.is_inventory_accounting}
                        for l in d.lines
                    ],
                    "inventory": [
                        {
                            "stock_item": stock_items[line.stock_item.casefold()],
                            "accounting_ledger": line.accounting_ledger,
                            "quantity": format(line.quantity, "f"),
                            "unit": line.unit,
                            "rate": format(line.rate, "f"),
                            "amount": format(line.amount, "f"),
                            "direction": line.direction,
                        }
                        for line in d.inventory
                    ],
                }
                job = await run_command_job(ctx.session, user=ctx.user, connector_id=target_ctx.connector_id, company_id=target_ctx.company.id, action=ACTION_VOUCHER_CREATE, payload=payload)
                result = {"status": job.status, "job_id": str(job.id), "error": job.error}
            if active_template is not None:
                result["template_id"] = str(active_template.id)
            state[str(d.index)] = result
            attempted.append((d, result))
            doc.import_state = dict(state)         # new dict object so the JSON column change is detected
            await ctx.session.commit()             # progress survives a crash: a posted voucher is never posted again
    finally:
        state.pop(LOCK_KEY, None)
        doc.import_state = dict(state)
        await ctx.session.commit()

    if await _record_completed_template_use(ctx, doc.id, state):
        await ctx.session.commit()

    count = lambda st: sum(1 for _, r in attempted if r["status"] == st)  # noqa: E731
    return s.ImportPostResult(
        document_id=doc.id, attempted=len(attempted), succeeded=count("SUCCEEDED"), failed=count("FAILED"), uncertain=count("UNCERTAIN"),
        skipped=count("SKIPPED"), remaining=len([d for d in todo if d.index not in {x.index for x, _ in attempted}]),
        results=[_voucher_out(d, r) for d, r in attempted],
    )


# ------------------------------------------------------------------ exports

async def create_export(ctx: CompanyContext, body: s.ExportRequest) -> s.DocumentOut:
    # Imported lazily: reports -> documents is not a dependency we want at import time.
    from app.domains.inventory import service as inventory
    from app.domains.reports import service as reports

    r, start, end = body.report, body.from_date, body.to_date
    if r == "daybook":
        data = await reports.daybook(ctx, day=None, start=start, end=end, limit=1000, offset=0)
    elif r in ("sales-register", "purchase-register"):
        data = await reports.register(ctx, family="sales" if r == "sales-register" else "purchases", start=start, end=end, limit=1000, offset=0)
    elif r == "trial-balance":
        data = await reports.trial_balance(ctx, start=start, end=end, hide_zero=body.hide_zero)
    elif r == "profit-loss":
        data = await reports.profit_loss(ctx, start=start, end=end, hide_zero=body.hide_zero)
    elif r == "balance-sheet":
        data = await reports.balance_sheet(ctx, end=body.as_on or end, hide_zero=body.hide_zero)
    elif r == "ledger":
        if not body.ledger:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "'ledger' is required for the ledger report")
        data = await reports.ledger_statement(ctx, ledger=body.ledger, start=start, end=end)
    elif r in ("receivables", "payables"):
        data = await reports.outstanding(ctx, kind="receivable" if r == "receivables" else "payable", end=body.as_on or end, hide_zero=body.hide_zero)
    elif r == "stock-summary":
        data = await inventory.stock_summary(ctx, search=None, group=None, as_on=body.as_on or end, limit=1000, offset=0)
    else:
        data = await inventory.valuation(ctx, search=None, group=None, as_on=body.as_on or end, limit=1000, offset=0)

    total = getattr(data, "total", None)
    if total is not None and total > len(getattr(data, "items", [])):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, f"The report has {total} rows; narrow the period so the export is complete (limit 1000).")

    org_id, company_id, user_id = ctx.company.organization_id, ctx.company.id, ctx.user.user_id
    header, rows = exports.tabulate(r, data)
    content = exports.to_csv(header, rows)
    storage_name, sha = storage.write_bytes(content, ".csv")
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    doc = Document(
        organization_id=org_id, company_id=company_id, created_by=user_id, kind="export",
        filename=f"{r}-{stamp}.csv", content_type="text/csv", size_bytes=len(content), sha256=sha, storage_name=storage_name,
        meta={"report": r, "rows": len(rows), "format": "csv",
              "params": {k: (v.isoformat() if hasattr(v, "isoformat") else v) for k, v in body.model_dump().items() if k != "report" and v not in (None, "")}},
        import_state={},
    )
    ctx.session.add(doc)
    try:
        await ctx.session.commit()
    except IntegrityError:           # byte-identical to an earlier export: hand back that one instead of storing a copy
        await ctx.session.rollback()
        storage.delete_file(storage_name)
        existing = (await ctx.session.execute(select(Document).where(
            Document.organization_id == org_id, Document.company_id == company_id, Document.kind == "export", Document.sha256 == sha))).scalar_one()
        return _out(existing)
    await ctx.session.refresh(doc)
    return _out(doc)
