"""Document Center: stored files, voucher imports from XML / Excel / CSV / text PDFs, and report exports."""

import logging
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
from app.domains.import_templates import ImportTemplate, get_template, record_successful_use
from app.domains.documents.storage import DocumentError
from app.domains.companies.models import TallyCompany
from app.domains.jobs.models import SyncJob
from app.domains.jobs.service import run_command_job
from app.domains.shared.reads import base_payload, fetch_masters
from app.domains.vouchers.service import FAMILIES
from app.websocket.protocol import ACTION_VOUCHER_CREATE

LOCK_KEY = "_lock"
LOCK_TTL = timedelta(minutes=10)
UPLOADED_KINDS = ("pdf", "invoice", "xml", "excel")
IMPORT_KINDS = ("xml", "excel")
logger = logging.getLogger(__name__)


def _out(d: Document) -> s.DocumentOut:
    return s.DocumentOut(
        id=d.id, kind=d.kind, filename=d.filename, content_type=d.content_type, size_bytes=d.size_bytes, sha256=d.sha256,
        note=d.note, meta=d.meta or {}, created_at=d.created_at, created_by=d.created_by,
    )


def _scope(ctx: CompanyContext):
    return Document.organization_id == ctx.company.organization_id, Document.company_id == ctx.company.id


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
    doc = Document(
        organization_id=org_id, company_id=company_id, created_by=user_id, kind=stored.kind,
        filename=stored.filename, content_type=stored.content_type, size_bytes=stored.size, sha256=stored.sha256,
        storage_name=stored.storage_name, note=(note or None) and note.strip()[:1000], meta={}, import_state={},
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
    return s.DocumentPage(items=[_out(d) for d in rows], total=total, limit=limit, offset=offset, counts_by_kind=counts)


async def get_document(ctx: CompanyContext, doc_id: uuid.UUID) -> Document:
    doc = (await ctx.session.execute(select(Document).where(*_scope(ctx), Document.id == doc_id))).scalar_one_or_none()
    if doc is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Document not found")   # same answer for "not yours" and "does not exist"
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
    return doc.kind in {"pdf", "invoice"} and Path(doc.filename).suffix.casefold() == ".pdf"


def _parse(
    doc: Document,
    voucher_type: str | None,
    sales_party_ledger: str | None = None,
    target_company_gstin: str | None = None,
    template: ImportTemplate | None = None,
) -> parsers.Parsed:
    if template is not None:
        extension = Path(doc.filename).suffix.casefold()
        if template.file_format == "pdf" and extension == ".pdf":
            return parsers.parse_invoice_pdf_template(file_path(doc).read_bytes(), template.mapping, doc.sha256[:8])
        if template.file_format == "spreadsheet" and extension in {".csv", ".xlsx"}:
            return parsers.parse_sheet(
                file_path(doc).read_bytes(), doc.filename, voucher_type, doc.sha256[:8],
                sales_party_ledger, column_mapping=template.mapping,
            )
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "This custom import template does not match the selected file format.")
    if _is_pdf_import(doc):
        return parsers.parse_invoice_pdf(
            file_path(doc).read_bytes(), doc.sha256[:8], target_company_gstin, voucher_type,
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
        requires_party_ledger=d.requires_party_ledger,
        invoice_total=d.invoice_total,
        lines=[s.ImportLine(ledger=l.ledger, amount=l.amount, side="Dr" if l.is_debit else "Cr", is_party=l.is_party) for l in d.lines],
        inventory=[
            s.ImportInventory(
                stock_item=line.stock_item, quantity=line.quantity, unit=line.unit, rate=line.rate, amount=line.amount,
                direction=line.direction, hsn_code=line.hsn_code, gst_rate=line.gst_rate,
                additional_description=line.additional_description,
            )
            for line in d.inventory
        ],
        errors=list(d.errors), posting=s.PostingState(**posting) if posting else None,
    )


async def _tally_names(ctx: CompanyContext, *, include_stock_items: bool = False) -> tuple[dict[str, str], dict[str, str], dict[str, str]]:
    """(ledgers, voucher types) keyed by casefolded name -> Tally's exact spelling."""
    ledgers = {r["name"].casefold(): r["name"] for r in await fetch_masters(ctx, "ledger")}
    types = {r["name"].casefold(): r["name"] for r in await fetch_masters(ctx, "voucher_type")}
    stock_items = (
        {r["name"].casefold(): r["name"] for r in await fetch_masters(ctx, "stock_item")}
        if include_stock_items else {}
    )
    for builtin in FAMILIES.values():      # Tally's built-in types always exist; do not depend on how a given Tally lists them
        types.setdefault(builtin.casefold(), builtin)
    return ledgers, types, stock_items


def _check_against_tally(
    d: parsers.Draft, ledgers: dict[str, str], types: dict[str, str], stock_items: dict[str, str] | None = None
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


async def preview_import(
    ctx: CompanyContext,
    doc_id: uuid.UUID,
    voucher_type: str | None,
    check_tally: bool,
    target_company_id: uuid.UUID | None = None,
    source_company_gstin: str | None = None,
    sales_party_ledger: str | None = None,
    template_id: uuid.UUID | None = None,
) -> s.ImportPreview:
    doc = await get_document(ctx, doc_id)
    template = await get_template(ctx.session, ctx, template_id, "invoice") if template_id else None
    target_ctx = await _target_context(ctx, target_company_id) if (_is_pdf_import(doc) or check_tally) else ctx
    parsed = _parse(doc, voucher_type, sales_party_ledger, target_ctx.company.gstin, template)
    sources = _source_companies(parsed.vouchers)
    vouchers_to_show = _for_source(parsed.vouchers, source_company_gstin)
    if check_tally:
        need_stock_items = any(d.inventory for d in vouchers_to_show)
        ledgers, types, stock_items = await _tally_names(target_ctx, include_stock_items=need_stock_items)
        for d in vouchers_to_show:
            _check_against_tally(d, ledgers, types, stock_items)
    state = {k: v for k, v in (doc.import_state or {}).items() if k != LOCK_KEY}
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
    parsed = _parse(doc, body.voucher_type, body.sales_party_ledger, target_ctx.company.gstin, template)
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
    ledgers, types, stock_items = await _tally_names(target_ctx, include_stock_items=need_stock_items)
    for d in selected_vouchers:
        _check_against_tally(d, ledgers, types, stock_items)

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
                         "is_party": l.is_party, "bill_ref": l.bill_ref}
                        for l in d.lines
                    ],
                    "inventory": [
                        {
                            "stock_item": stock_items[line.stock_item.casefold()],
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
            if template is not None:
                result["template_id"] = str(template.id)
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
