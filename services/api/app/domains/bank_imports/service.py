"""Bank statement import: upload -> extract (draft) -> review -> post vouchers through the Bridge.

Accounting-safety rules this module enforces (they come from the engine's own README and from how the Bridge works):

* Extraction output is a DRAFT. Nothing is posted until a human approves each row, picks the counter-ledger and
  the bank ledger, and the import passes the balance, duplicate and ledger-existence checks.
* Every voucher is posted through the normal job path: persisted first, idempotent by job id, UNCERTAIN (never
  FAILED) when the outcome is unknown, resolved by the Bridge's own reconciliation.
* The uploaded statement file is deleted right after extraction. The PDF password is used in memory only: it is
  never stored, logged or returned. Statement contents (narrations, account numbers) are never logged.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import re
import uuid
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from fastapi import UploadFile
from sqlalchemy import delete, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.database import SessionLocal
from app.core.dependencies import CompanyContext
from app.domains.bank_imports import engine
from app.domains.bank_imports import tabular
from app.domains.bank_imports.models import BankImport, BankImportTransaction, BankLedgerRule
from app.domains.bank_imports.schemas import (
    BalanceCheck,
    BalanceMismatch,
    ImportDetail,
    ImportSummary,
    PostingState,
    TransactionOut,
)
from app.domains.import_templates import ImportTemplate, get_template, record_successful_use
from app.domains.jobs.models import SyncJob
from app.domains.jobs.service import _transition, create_command_job, dispatch_job
from app.domains.masters.ledgers.service import ledger_service
from app.domains.unsupported_files import service as unsupported_files_service
from app.websocket.dispatcher import ConnectorCommandFailed, execute_connector_command
from app.websocket.manager import CommandUncertain, ConnectorOffline
from app.websocket.protocol import ACTION_LEDGER_LIST, ACTION_MASTER_LIST, ACTION_VOUCHER_CREATE

logger = logging.getLogger("tallyentry.bank_imports")

CENT = Decimal("0.01")
MAGIC = {
    ".pdf": (b"%PDF",),
    ".png": (b"\x89PNG\r\n\x1a\n",),
    ".jpg": (b"\xff\xd8\xff",),
    ".jpeg": (b"\xff\xd8\xff",),
    ".tif": (b"II*\x00", b"MM\x00*"),
    ".tiff": (b"II*\x00", b"MM\x00*"),
    ".bmp": (b"BM",),
    ".xlsx": (b"PK\x03\x04",),
}
TABULAR_EXTENSIONS = {".csv", ".xlsx"}
# Rows in these posting states count as "already handled": they are never posted again.
LIVE_JOB_STATES = ("QUEUED", "SENT", "ACCEPTED", "UNCERTAIN", "SUCCEEDED")
IN_FLIGHT_JOB_STATES = ("QUEUED", "SENT", "ACCEPTED")
_XML_ILLEGAL = re.compile("[^\u0009\u000a\u000d\u0020-\ud7ff\ue000-\ufffd\U00010000-\U0010ffff]")
_SUGGESTION_STOP_WORDS = {
    "the", "and", "for", "from", "to", "via", "ref", "reference", "payment", "paid", "transfer", "txn",
    "transaction", "upi", "neft", "imps", "rtgs", "pos", "debit", "credit", "dr", "cr", "online",
}


class BankImportError(Exception):
    """A request-level problem with an HTTP status. `problems` lists row-level issues when there are any."""

    def __init__(self, status_code: int, message: str, problems: list[dict[str, Any]] | None = None):
        super().__init__(message)
        self.status_code = status_code
        self.message = message
        self.problems = problems or []


# ======================================================================= upload + extraction

_extract_slots: asyncio.Semaphore | None = None
_background: set[asyncio.Task] = set()


def _spawn(coro) -> None:
    task = asyncio.create_task(coro)
    _background.add(task)  # keep a reference so the task is not garbage-collected mid-flight
    task.add_done_callback(_background.discard)


def _slots() -> asyncio.Semaphore:
    global _extract_slots
    if _extract_slots is None:
        _extract_slots = asyncio.Semaphore(get_settings().bank_import_extract_concurrency)
    return _extract_slots


async def _save_upload(upload: UploadFile) -> tuple[Path, str, int, str]:
    """Stream the upload to a private server-side file (generated name; the client's name is never used as a path)."""
    settings = get_settings()
    original = Path(upload.filename or "statement").name[:255] or "statement"
    ext = Path(original).suffix.lower()
    if ext not in engine.SUPPORTED_EXTENSIONS | TABULAR_EXTENSIONS:
        raise BankImportError(415, f"Unsupported file type '{ext}'. Upload PDF/image, CSV, or Excel (.xlsx).")

    directory = Path(settings.bank_import_dir)
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    dest = directory / f"{uuid.uuid4().hex}{ext}"
    sha = hashlib.sha256()
    size = 0
    first = b""
    try:
        with open(dest, "xb") as fh:
            while chunk := await upload.read(1024 * 1024):
                size += len(chunk)
                if size > settings.bank_import_max_upload_bytes:
                    raise BankImportError(
                        413, f"File exceeds the {settings.bank_import_max_upload_bytes // (1024 * 1024)} MB upload limit."
                    )
                if not first:
                    first = chunk[:16]
                sha.update(chunk)
                fh.write(chunk)
        if size == 0:
            raise BankImportError(422, "The uploaded statement is empty.")
        if ext in MAGIC and not any(first.startswith(sig) for sig in MAGIC[ext]):
            raise BankImportError(415, f"The file content does not look like a {ext} file.")
    except BaseException:
        dest.unlink(missing_ok=True)
        raise
    return dest, sha.hexdigest(), size, original


async def start_import(
    session: AsyncSession,
    ctx: CompanyContext,
    upload: UploadFile,
    bank_key: str | None,
    pdf_password: str | None,
    template_id: uuid.UUID | None = None,
) -> BankImport:
    original_ext = Path(upload.filename or "").suffix.lower()
    is_tabular = original_ext in TABULAR_EXTENSIONS
    template = None
    if template_id is not None:
        template = await get_template(session, ctx, template_id, "bank_statement")
        allowed_format = "spreadsheet" if is_tabular else "pdf" if original_ext == ".pdf" else ""
        if template.file_format != allowed_format:
            raise BankImportError(422, "This custom import template does not match the selected file format.")
        if not is_tabular and original_ext != ".pdf":
            raise BankImportError(422, "Custom templates support PDF, CSV, and XLSX files.")
    if not is_tabular and not engine.is_available() and template is None:
        raise BankImportError(503, "Bank statement import is not available: the extraction engine is not installed.")
    bank_key = bank_key.strip().upper() if bank_key and bank_key.strip() else None
    if template is None and not is_tabular and bank_key and bank_key not in {b["key"].upper() for b in engine.supported_banks()}:
        raise BankImportError(422, f"Unsupported bank '{bank_key}'.")

    path, sha, _size, original = await _save_upload(upload)
    org, company = ctx.company.organization_id, ctx.company.id

    existing = (
        await session.execute(
            select(BankImport).where(
                BankImport.organization_id == org, BankImport.company_id == company, BankImport.source_sha256 == sha
            )
        )
    ).scalar_one_or_none()
    if existing is not None:
        if existing.status != "FAILED":
            path.unlink(missing_ok=True)
            raise BankImportError(409, f"This statement file was already imported (import {existing.id}).")
        await session.delete(existing)  # a failed attempt may simply be retried
        await session.commit()

    imp = BankImport(
        organization_id=org,
        company_id=company,
        created_by=ctx.user.user_id,
        source_filename=original,
        source_sha256=sha,
        template_id=template.id if template else None,
        status="PROCESSING",
        warnings=[],
    )
    session.add(imp)
    await session.commit()
    logger.info("bank import %s created for company %s (%s)", imp.id, company, path.suffix)
    _spawn(_extract(imp.id, path, bank_key, pdf_password, template.mapping if template else None))
    return imp


def _safe_error(exc: Exception) -> str:
    """A message safe to show the user and store. Never includes statement contents or the password."""
    if isinstance(exc, engine.BankEngineUnavailable):
        return "The extraction engine is not installed."
    if isinstance(exc, ImportError):  # e.g. easyocr/pdf2image missing: a server setup problem, not a bad statement
        return "This statement needs OCR (scanned pages) and the OCR component is not installed on the server."
    if isinstance(exc, ValueError):  # the engine's own validation messages (unsupported bank, empty file, ...)
        return str(exc)[:300]
    name = type(exc).__name__.lower()
    if "password" in name:
        return "The PDF is password protected and the password is missing or wrong."
    return "The statement could not be processed. Check that it is a clear, unmodified statement from a supported bank."


def _parse_iso(value: str | None) -> date | None:
    if not value:
        return None
    try:
        return date.fromisoformat(value[:10]) if len(value) >= 10 else None
    except ValueError:
        return None


def _dec(value: Any) -> Decimal:
    try:
        return Decimal(str(value)).quantize(CENT)
    except (InvalidOperation, ValueError, TypeError):
        return Decimal("0.00")


async def _record_unsupported_bank_import(import_id: uuid.UUID, path: Path, error_message: str) -> None:
    if not path.exists():
        return
    try:
        async with SessionLocal() as session:
            imp = await session.get(BankImport, import_id)
            if imp is None:
                return
            await unsupported_files_service.record_from_path(
                source="bank_statement",
                organization_id=imp.organization_id,
                company_id=imp.company_id,
                reported_by=str(imp.created_by),
                filename=imp.source_filename,
                source_path=path,
                error_message=error_message,
                content_type=None,
            )
    except Exception:
        logger.warning("Failed to record unsupported bank import %s", import_id, exc_info=True)


async def _extract(
    import_id: uuid.UUID,
    path: Path,
    bank_key: str | None,
    pdf_password: str | None,
    column_mapping: dict[str, str] | None = None,
) -> None:
    settings = get_settings()
    try:
        async with _slots():
            try:
                if path.suffix.lower() in TABULAR_EXTENSIONS:
                    result = await asyncio.to_thread(tabular.parse_statement, path, column_mapping)
                elif column_mapping is not None:
                    result = await asyncio.to_thread(tabular.parse_pdf_statement, path, column_mapping)
                else:
                    result = await asyncio.to_thread(engine.process_statement, str(path), bank_key, pdf_password)
            except Exception as exc:
                # Log the exception TYPE only: the message can quote statement text.
                logger.warning("bank import %s failed: %s", import_id, type(exc).__name__)
                safe_msg = _safe_error(exc)
                if "password" not in type(exc).__name__.lower() and not isinstance(
                    exc, (engine.BankEngineUnavailable, ImportError)
                ):
                    await _record_unsupported_bank_import(import_id, path, safe_msg)
                await _mark_failed(import_id, safe_msg)
                return
        if not result.get("bank_account_number"):
            result.setdefault("warnings", []).append(
                "The bank account number could not be extracted. Confirm the account number before creating a bank ledger."
            )
        if not (result.get("transactions") or []):
            await _record_unsupported_bank_import(
                import_id,
                path,
                "No transactions could be extracted from this bank statement.",
            )
    finally:
        pdf_password = None  # noqa: F841 - drop the reference; it was never stored
        path.unlink(missing_ok=True)  # the statement never outlives extraction

    rows = result.get("transactions") or []
    if len(rows) > settings.bank_import_max_transactions:
        await _mark_failed(
            import_id,
            f"The statement has {len(rows)} transactions; the limit is {settings.bank_import_max_transactions} per import. "
            "Split it by period and import the parts.",
        )
        return

    async with SessionLocal() as session:
        imp = await session.get(BankImport, import_id)
        if imp is None:
            return  # deleted while processing
        imp.detected_bank = result.get("detected_bank")
        imp.bank_label = result.get("bank_label")
        imp.bank_ledger_name = result.get("bank_ledger_name")
        imp.bank_account_number = result.get("bank_account_number")
        imp.opening_balance = _dec(result.get("opening_balance"))
        imp.closing_balance = None if result.get("closing_balance") is None else _dec(result["closing_balance"])
        imp.warnings = list(result.get("warnings") or [])
        rules = list(
            (
                await session.execute(
                    select(BankLedgerRule).where(
                        BankLedgerRule.organization_id == imp.organization_id,
                        BankLedgerRule.company_id == imp.company_id,
                    )
                )
            ).scalars()
        )
        for i, t in enumerate(rows, start=1):
            raw_date = t.get("date")
            parsed = _parse_iso(raw_date)
            extracted_ledger = str(t.get("ledger_name") or "Suspense")[:255]
            rule_ledger, _, _ = _matched_rule(str(t.get("narration") or ""), rules)
            if (
                extracted_ledger.strip().casefold() == "suspense"
                and rule_ledger
                and rule_ledger.strip().casefold() != (imp.bank_ledger_name or "").strip().casefold()
            ):
                extracted_ledger = rule_ledger
            session.add(
                BankImportTransaction(
                    import_id=import_id,
                    seq=i,
                    txn_date=parsed,
                    raw_date=None if parsed else (str(raw_date)[:64] if raw_date else None),
                    narration=str(t.get("narration") or ""),
                    cheque_reference=(t.get("cheque_reference") or None) and str(t["cheque_reference"])[:64],
                    voucher_type=(str(t["voucher_type"]).strip()[:255] if t.get("voucher_type") else None),
                    debit=_dec(t.get("debit")),
                    credit=_dec(t.get("credit")),
                    running_balance=None if t.get("running_balance") is None else _dec(t["running_balance"]),
                    ledger_name=extracted_ledger,
                    review_status="PENDING",
                    confidence_status=str(t.get("confidence_status") or "needs_review"),
                    extraction_notes=list(t.get("validation_messages") or []),
                )
            )
        imp.status = "READY"
        await session.commit()
    logger.info("bank import %s extracted: %d transactions", import_id, len(rows))


async def _mark_failed(import_id: uuid.UUID, message: str) -> None:
    async with SessionLocal() as session:
        imp = await session.get(BankImport, import_id)
        if imp is not None:
            imp.status = "FAILED"
            imp.error = message
            await session.commit()


# ======================================================================= reading + validation

def check_balance_chain(imp: BankImport, txns: list[BankImportTransaction]) -> BalanceCheck:
    """Does opening + credits - debits reproduce the statement's own running balance on every row?

    This is the only independent check on extraction accuracy we have: a mis-read amount or date breaks the chain.
    """
    prev = imp.opening_balance if imp.opening_balance is not None else Decimal("0.00")
    mismatches: list[BalanceMismatch] = []
    checked = 0
    for t in sorted(txns, key=lambda x: x.seq):
        expected = prev + t.credit - t.debit
        if t.running_balance is not None:
            checked += 1
            if abs(expected - t.running_balance) > CENT:
                mismatches.append(BalanceMismatch(seq=t.seq, expected=expected, reported=t.running_balance))
            prev = t.running_balance  # resync so one bad row does not flag every row after it
        else:
            prev = expected
    reported = txns and max(txns, key=lambda x: x.seq).running_balance or None
    note = None
    if checked == 0:
        note = "The statement has no running balances, so the extracted amounts cannot be cross-checked."
    elif len(mismatches) > max(3, checked // 3):
        note = "Many rows do not reconcile. The statement may be in newest-first order or the opening balance may be misread."
    return BalanceCheck(
        verifiable=checked > 0,
        ok=checked > 0 and not mismatches,
        rows_checked=checked,
        mismatches=mismatches[:50],
        expected_closing=prev if checked else None,
        reported_closing=reported,
        note=note,
    )


def row_issues(t: BankImportTransaction, bank_ledger: str | None) -> list[str]:
    """Blocking problems with one row as it stands now."""
    issues = []
    if t.txn_date is None:
        issues.append("Date is missing or unreadable; set it before approving.")
    if t.debit < 0 or t.credit < 0:
        issues.append("Amount is negative.")
    if t.debit > 0 and t.credit > 0:
        issues.append("Both a debit and a credit are set; a transaction can only be one of them.")
    if t.debit == 0 and t.credit == 0:
        issues.append("No amount was extracted.")
    if not (t.ledger_name or "").strip():
        issues.append("Choose the ledger this transaction belongs to.")
    elif bank_ledger and t.ledger_name.strip().casefold() == bank_ledger.strip().casefold():
        issues.append("The counter-ledger cannot be the bank ledger itself.")
    return issues


async def _job_states(session: AsyncSession, job_ids: list[uuid.UUID]) -> dict[uuid.UUID, SyncJob]:
    if not job_ids:
        return {}
    rows = (await session.execute(select(SyncJob).where(SyncJob.id.in_(job_ids)))).scalars()
    return {j.id: j for j in rows}


async def _record_successful_template_use(
    session: AsyncSession,
    imp: BankImport,
    txns: list[BankImportTransaction],
    jobs: dict[uuid.UUID, SyncJob],
) -> bool:
    if imp.template_id is None or not any(
        txn.job_id in jobs and jobs[txn.job_id].status == "SUCCEEDED" for txn in txns
    ):
        return False
    return await record_successful_use(session, imp.template_id, "bank_import", imp.id)


def _posting(t: BankImportTransaction, jobs: dict[uuid.UUID, SyncJob]) -> PostingState:
    if t.job_id is None or t.job_id not in jobs:
        return PostingState()
    j = jobs[t.job_id]
    return PostingState(status=j.status, job_id=j.id, error=j.error)


def _counts(txns: list[BankImportTransaction], jobs: dict[uuid.UUID, SyncJob]) -> dict[str, int]:
    c: dict[str, int] = {"total": len(txns), "pending": 0, "approved": 0, "skipped": 0}
    for t in txns:
        c[t.review_status.lower()] = c.get(t.review_status.lower(), 0) + 1
        st = _posting(t, jobs).status
        if st != "NOT_POSTED":
            key = "posted" if st == "SUCCEEDED" else st.lower()
            c[key] = c.get(key, 0) + 1
    return c


async def _load_txns(session: AsyncSession, import_id: uuid.UUID) -> list[BankImportTransaction]:
    return list(
        (
            await session.execute(
                select(BankImportTransaction)
                .where(BankImportTransaction.import_id == import_id)
                .order_by(BankImportTransaction.seq)
            )
        ).scalars()
    )


async def get_import(session: AsyncSession, ctx: CompanyContext, import_id: uuid.UUID) -> BankImport:
    imp = await session.get(BankImport, import_id)
    # Tenant isolation: wrong organization OR wrong company looks exactly like "does not exist".
    if imp is None or imp.organization_id != ctx.company.organization_id or imp.company_id != ctx.company.id:
        raise BankImportError(404, "Bank import not found")
    return imp


async def list_imports(session: AsyncSession, ctx: CompanyContext) -> list[ImportSummary]:
    imps = (
        await session.execute(
            select(BankImport)
            .where(BankImport.organization_id == ctx.company.organization_id, BankImport.company_id == ctx.company.id)
            .order_by(BankImport.created_at.desc())
            .limit(100)
        )
    ).scalars().all()
    out = []
    usage_recorded = False
    for imp in imps:
        txns = await _load_txns(session, imp.id)
        jobs = await _job_states(session, [t.job_id for t in txns if t.job_id])
        usage_recorded = await _record_successful_template_use(session, imp, txns, jobs) or usage_recorded
        out.append(ImportSummary.model_validate(imp).model_copy(update={"counts": _counts(txns, jobs)}))
    if usage_recorded:
        await session.commit()
    return out


async def import_detail(session: AsyncSession, ctx: CompanyContext, import_id: uuid.UUID) -> ImportDetail:
    imp = await get_import(session, ctx, import_id)
    txns = await _load_txns(session, imp.id)
    jobs = await _job_states(session, [t.job_id for t in txns if t.job_id])
    if await _record_successful_template_use(session, imp, txns, jobs):
        await session.commit()
    rules = list(
        (
            await session.execute(
                select(BankLedgerRule).where(
                    BankLedgerRule.organization_id == ctx.company.organization_id,
                    BankLedgerRule.company_id == ctx.company.id,
                )
            )
        ).scalars()
    )
    suggestion_history: list[tuple[set[str], str]] = []
    def needs_ledger_suggestion(txn: BankImportTransaction) -> bool:
        ledger_key = txn.ledger_name.strip().casefold()
        return txn.review_status in {"PENDING", "APPROVED"} and not _locked(txn, jobs) and (
            ledger_key == "suspense"
            or bool(imp.bank_ledger_name and ledger_key == imp.bank_ledger_name.strip().casefold())
        )

    if any(needs_ledger_suggestion(t) for t in txns):
        history = (
            await session.execute(
                select(
                    BankImportTransaction.narration,
                    BankImportTransaction.ledger_name,
                    BankImport.bank_ledger_name,
                )
                .join(BankImport, BankImportTransaction.import_id == BankImport.id)
                .where(
                    BankImport.organization_id == ctx.company.organization_id,
                    BankImport.company_id == ctx.company.id,
                    BankImport.id != imp.id,
                    or_(
                        BankImportTransaction.review_status == "APPROVED",
                        BankImportTransaction.posted_fingerprint.is_not(None),
                    ),
                )
                .order_by(BankImport.created_at.desc(), BankImportTransaction.seq.desc())
                .limit(1000)
            )
        ).all()
        suggestion_history = [
            (tokens, ledger_name)
            for narration, ledger_name, historical_bank_ledger in history
            if (tokens := _narration_tokens(narration))
            and ledger_name.strip()
            and ledger_name.strip().casefold() != "suspense"
            and (
                not historical_bank_ledger
                or ledger_name.strip().casefold() != historical_bank_ledger.strip().casefold()
            )
        ]
    suggestions = {
        t.id: _suggest_ledger(t.narration, suggestion_history)
        for t in txns
        if needs_ledger_suggestion(t)
    }
    rows = []
    for t in txns:
        suggested_ledger, match_count = suggestions.get(t.id, (None, 0))
        rule_ledger, rule_keyword, rule_conflict = _matched_rule(t.narration, rules)
        rows.append(
            TransactionOut(
                id=t.id,
                seq=t.seq,
                date=t.txn_date,
                raw_date=t.raw_date,
                narration=t.narration,
                cheque_reference=t.cheque_reference,
                voucher_type=t.voucher_type,
                debit=t.debit,
                credit=t.credit,
                running_balance=t.running_balance,
                ledger_name=t.ledger_name,
                suggested_ledger_name=suggested_ledger,
                suggestion_match_count=match_count,
                matched_rule_keyword=rule_keyword if rule_ledger and t.ledger_name.casefold() == rule_ledger.casefold() else None,
                rule_conflict=rule_conflict,
                review_status=t.review_status,
                confidence_status=t.confidence_status,
                extraction_notes=list(t.extraction_notes or []),
                issues=row_issues(t, imp.bank_ledger_name),
                posting=_posting(t, jobs),
            )
        )
    base = ImportSummary.model_validate(imp).model_copy(update={"counts": _counts(txns, jobs)})
    return ImportDetail(
        **base.model_dump(),
        bank_account_number=imp.bank_account_number,
        transactions=rows,
        balance_check=check_balance_chain(imp, txns) if imp.status == "READY" else None,
    )


def _rule_matches(narration: str, keyword: str) -> bool:
    words = keyword.casefold().split()
    if not words:
        return False
    phrase = r"\s+".join(re.escape(word) for word in words)
    return bool(re.search(rf"(?<!\w){phrase}(?!\w)", narration.casefold()))


def _matched_rule(narration: str, rules: list[BankLedgerRule]) -> tuple[str | None, str | None, bool]:
    matches = [
        rule for rule in rules
        if rule.ledger_name.strip().casefold() != "suspense" and _rule_matches(narration, rule.keyword)
    ]
    ledgers = {rule.ledger_name.casefold() for rule in matches}
    if len(ledgers) != 1:
        return None, None, bool(matches)
    chosen = max(matches, key=lambda rule: len(rule.keyword))
    return chosen.ledger_name, chosen.keyword, False


async def list_ledger_rules(session: AsyncSession, ctx: CompanyContext) -> list[BankLedgerRule]:
    return list(
        (
            await session.execute(
                select(BankLedgerRule)
                .where(
                    BankLedgerRule.organization_id == ctx.company.organization_id,
                    BankLedgerRule.company_id == ctx.company.id,
                )
                .order_by(BankLedgerRule.keyword)
            )
        ).scalars()
    )


async def save_ledger_rule(
    session: AsyncSession, ctx: CompanyContext, import_id: uuid.UUID, *, keyword: str, ledger_name: str
) -> ImportDetail:
    imp = await get_import(session, ctx, import_id)
    _ensure_editable(imp)
    normalized_keyword = " ".join(keyword.split())
    target_ledger = ledger_name.strip()
    if target_ledger.casefold() == "suspense":
        raise BankImportError(422, "Suspense is only a fallback; choose a specific ledger for a narration rule.")
    if imp.bank_ledger_name and target_ledger.casefold() == imp.bank_ledger_name.strip().casefold():
        raise BankImportError(422, "The bank ledger cannot be assigned as a counter-ledger rule.")
    if not re.search(r"[^\W_]", normalized_keyword, re.UNICODE):
        raise BankImportError(422, "The keyword must contain at least one letter or number.")

    rule = (
        await session.execute(
            select(BankLedgerRule).where(
                BankLedgerRule.organization_id == ctx.company.organization_id,
                BankLedgerRule.company_id == ctx.company.id,
                func.lower(BankLedgerRule.keyword) == normalized_keyword.casefold(),
            )
        )
    ).scalar_one_or_none()
    if rule is None:
        rule = BankLedgerRule(
            organization_id=ctx.company.organization_id,
            company_id=ctx.company.id,
            keyword=normalized_keyword,
            ledger_name=target_ledger,
        )
        session.add(rule)
    else:
        rule.keyword = normalized_keyword
        rule.ledger_name = target_ledger

    rules = await list_ledger_rules(session, ctx)
    imports = list(
        (
            await session.execute(
                select(BankImport).where(
                    BankImport.organization_id == ctx.company.organization_id,
                    BankImport.company_id == ctx.company.id,
                )
            )
        ).scalars()
    )
    for bank_import in imports:
        txns = await _load_txns(session, bank_import.id)
        jobs = await _job_states(session, [txn.job_id for txn in txns if txn.job_id])
        for txn in txns:
            if (
                txn.review_status not in {"PENDING", "APPROVED"}
                or txn.ledger_name.strip().casefold() != "suspense"
                or _locked(txn, jobs)
            ):
                continue
            matched_ledger, _, conflict = _matched_rule(txn.narration, rules)
            if (
                matched_ledger
                and not conflict
                and matched_ledger.strip().casefold() != (bank_import.bank_ledger_name or "").strip().casefold()
            ):
                txn.ledger_name = matched_ledger
                if txn.review_status == "APPROVED":
                    txn.review_status = "PENDING"
    await session.commit()
    return await import_detail(session, ctx, import_id)


async def delete_ledger_rule(session: AsyncSession, ctx: CompanyContext, rule_id: uuid.UUID) -> None:
    rule = await session.get(BankLedgerRule, rule_id)
    if (
        rule is None
        or rule.organization_id != ctx.company.organization_id
        or rule.company_id != ctx.company.id
    ):
        raise BankImportError(404, "Ledger rule not found.")
    await session.delete(rule)
    await session.commit()


def _narration_tokens(value: str) -> set[str]:
    return {
        token
        for token in re.findall(r"[a-z]{3,}", value.casefold())
        if token not in _SUGGESTION_STOP_WORDS
    }


def _suggest_ledger(narration: str, history: list[tuple[set[str], str]]) -> tuple[str | None, int]:
    current = _narration_tokens(narration)
    if not current:
        return None, 0

    votes: dict[str, tuple[str, list[float]]] = {}
    for previous, ledger_name in history:
        if not previous or not ledger_name.strip():
            continue
        shared = len(current & previous)
        if not shared:
            continue
        similarity = shared / len(current | previous)
        if similarity < 0.66:
            continue
        name = ledger_name.strip()
        key = name.casefold()
        if key not in votes:
            votes[key] = (name, [])
        votes[key][1].append(similarity)

    if not votes:
        return None, 0
    ranked = sorted(votes.values(), key=lambda item: (sum(item[1]), len(item[1])), reverse=True)
    if len(ranked) > 1:
        first_score = (sum(ranked[0][1]), len(ranked[0][1]))
        second_score = (sum(ranked[1][1]), len(ranked[1][1]))
        if first_score == second_score:
            return None, 0
    return ranked[0][0], len(ranked[0][1])


# ======================================================================= review

def _ensure_editable(imp: BankImport) -> None:
    if imp.status != "READY":
        raise BankImportError(409, f"This import is {imp.status}; it cannot be edited.")


def _locked(t: BankImportTransaction, jobs: dict[uuid.UUID, SyncJob]) -> bool:
    """Posted or being posted rows are frozen; a definitively FAILED row may be corrected and posted again."""
    return t.job_id is not None and t.job_id in jobs and jobs[t.job_id].status in LIVE_JOB_STATES


async def set_bank_ledger(session: AsyncSession, ctx: CompanyContext, import_id: uuid.UUID, name: str) -> None:
    imp = await get_import(session, ctx, import_id)
    _ensure_editable(imp)
    txns = await _load_txns(session, imp.id)
    jobs = await _job_states(session, [t.job_id for t in txns if t.job_id])
    if any(_locked(t, jobs) for t in txns) and imp.bank_ledger_name and imp.bank_ledger_name != name:
        raise BankImportError(409, "Vouchers from this import were already posted against another bank ledger.")
    imp.bank_ledger_name = name.strip()
    await session.commit()


async def set_bank_account_number(session: AsyncSession, ctx: CompanyContext, import_id: uuid.UUID, number: str) -> None:
    imp = await get_import(session, ctx, import_id)
    _ensure_editable(imp)
    txns = await _load_txns(session, imp.id)
    jobs = await _job_states(session, [t.job_id for t in txns if t.job_id])
    if any(_locked(t, jobs) for t in txns) and imp.bank_account_number != number:
        raise BankImportError(409, "Vouchers from this import were already posted; its bank account number is locked.")
    imp.bank_account_number = number
    await session.commit()


async def create_bank_ledger(session: AsyncSession, ctx: CompanyContext, import_id: uuid.UUID):
    imp = await get_import(session, ctx, import_id)
    _ensure_editable(imp)
    if not imp.bank_account_number:
        raise BankImportError(422, "No bank account number was extracted. Select an existing bank ledger or verify the statement.")

    account_number = re.sub(r"\D", "", imp.bank_account_number)
    if not 6 <= len(account_number) <= 20:
        raise BankImportError(422, "The extracted bank account number is incomplete. Select an existing ledger or verify the statement.")
    bank_label = (imp.bank_label or imp.detected_bank or "Bank").strip()
    ledger_name = f"{bank_label} - A/c ending {account_number[-4:]}"
    txns = await _load_txns(session, imp.id)
    jobs = await _job_states(session, [txn.job_id for txn in txns if txn.job_id])
    if (
        any(_locked(txn, jobs) for txn in txns)
        and imp.bank_ledger_name
        and imp.bank_ledger_name.casefold() != ledger_name.casefold()
    ):
        raise BankImportError(409, "Vouchers from this import were already posted against another bank ledger.")
    known = await _tally_ledger_names(ctx)
    existing_name = known.get(ledger_name.casefold())
    if existing_name:
        imp.bank_ledger_name = existing_name
        await session.commit()
        return {"ledger_name": existing_name, "status": "SUCCEEDED", "job_id": None, "error": None}

    job = await ledger_service.create_ledger(
        ctx,
        {
            "name": ledger_name,
            "parent_group": "Bank Accounts",
            "opening_balance": "0.00",
            "bank_account_number": account_number,
        },
    )
    if job.status == "SUCCEEDED":
        imp.bank_ledger_name = ledger_name
        await session.commit()
    return {"ledger_name": ledger_name, "status": job.status, "job_id": job.id, "error": job.error}


async def update_transactions(
    session: AsyncSession,
    ctx: CompanyContext,
    import_id: uuid.UUID,
    ids: list[uuid.UUID],
    *,
    txn_date: date | None = None,
    narration: str | None = None,
    ledger_name: str | None = None,
    review_status: str | None = None,
) -> int:
    imp = await get_import(session, ctx, import_id)
    _ensure_editable(imp)
    txns = [t for t in await _load_txns(session, imp.id) if t.id in set(ids)]
    if len(txns) != len(set(ids)):
        raise BankImportError(404, "One or more transactions were not found in this import.")
    jobs = await _job_states(session, [t.job_id for t in txns if t.job_id])

    problems: list[dict[str, Any]] = []
    content_changed = any(v is not None for v in (txn_date, narration, ledger_name))
    for t in txns:
        if _locked(t, jobs):
            problems.append({"seq": t.seq, "code": "LOCKED", "message": "Already posted or being posted; it can no longer be changed."})
            continue
        if (
            ledger_name is not None
            and imp.bank_ledger_name
            and ledger_name.strip().casefold() == imp.bank_ledger_name.strip().casefold()
        ):
            problems.append({
                "seq": t.seq,
                "code": "COUNTER_LEDGER_IS_BANK",
                "message": "The bank ledger cannot be used as its own counter-ledger.",
            })
            continue
        if txn_date is not None:
            t.txn_date, t.raw_date = txn_date, None
        if narration is not None:
            t.narration = narration
        if ledger_name is not None:
            t.ledger_name = ledger_name.strip()
        # Changing what would be posted withdraws any earlier approval; the user must approve the new content.
        if content_changed and review_status is None and t.review_status == "APPROVED":
            t.review_status = "PENDING"
        if review_status is not None:
            if review_status == "APPROVED":
                blockers = row_issues(t, imp.bank_ledger_name)
                if blockers:
                    problems.append({"seq": t.seq, "code": "NOT_APPROVABLE", "message": blockers[0]})
                    continue
            t.review_status = review_status
    if problems:
        await session.rollback()
        raise BankImportError(422, "Some transactions could not be updated; nothing was changed.", problems)
    await session.commit()
    return len(txns)


async def auto_assign_ledgers(
    session: AsyncSession,
    ctx: CompanyContext,
    import_id: uuid.UUID,
    assignments: list[tuple[uuid.UUID, str]],
) -> int:
    imp = await get_import(session, ctx, import_id)
    _ensure_editable(imp)
    assignment_by_id = dict(assignments)
    if len(assignment_by_id) != len(assignments):
        raise BankImportError(422, "Each transaction may only be assigned once per request.")

    txns = await _load_txns(session, imp.id)
    txns_by_id = {txn.id: txn for txn in txns}
    if any(transaction_id not in txns_by_id for transaction_id in assignment_by_id):
        raise BankImportError(404, "One or more transactions were not found in this import.")
    jobs = await _job_states(
        session,
        [txns_by_id[transaction_id].job_id for transaction_id in assignment_by_id if txns_by_id[transaction_id].job_id],
    )
    updated = 0
    bank_ledger = (imp.bank_ledger_name or "").strip().casefold()
    for transaction_id, ledger_name in assignment_by_id.items():
        txn = txns_by_id[transaction_id]
        target_ledger = ledger_name.strip()
        if (
            txn.review_status == "SKIPPED"
            or txn.ledger_name.strip().casefold() != "suspense"
            or _locked(txn, jobs)
            or not target_ledger
            or target_ledger.casefold() in {"suspense", bank_ledger}
        ):
            continue
        if target_ledger.casefold() != txn.ledger_name.strip().casefold():
            txn.ledger_name = target_ledger
            if txn.review_status == "APPROVED":
                txn.review_status = "PENDING"
            updated += 1
    await session.commit()
    return updated


async def delete_import(session: AsyncSession, ctx: CompanyContext, import_id: uuid.UUID) -> None:
    imp = await get_import(session, ctx, import_id)
    txns = await _load_txns(session, imp.id)
    jobs = await _job_states(session, [t.job_id for t in txns if t.job_id])
    if any(_locked(t, jobs) for t in txns):
        raise BankImportError(409, "Vouchers from this import were posted (or may have been); it must be kept as the audit trail.")
    await session.execute(delete(BankImportTransaction).where(BankImportTransaction.import_id == imp.id))
    await session.delete(imp)
    await session.commit()


# ======================================================================= posting

def _norm(text: str) -> str:
    return " ".join((text or "").split()).casefold()


def fingerprints(txns: list[BankImportTransaction]) -> dict[uuid.UUID, str]:
    """A stable identity for what a row would post. Identical rows inside one statement (two coffees, same day, same
    amount) get distinct fingerprints through an occurrence counter, so they are not mistaken for each other."""
    seen: dict[str, int] = {}
    out: dict[uuid.UUID, str] = {}
    for t in sorted(txns, key=lambda x: x.seq):
        key = "|".join([str(t.txn_date), str(t.debit), str(t.credit), _norm(t.narration), _norm(t.cheque_reference or "")])
        seen[key] = seen.get(key, 0) + 1
        out[t.id] = hashlib.sha256(f"{key}|{seen[key]}".encode()).hexdigest()
    return out


def _xml_safe(text: str, limit: int) -> str:
    return " ".join(_XML_ILLEGAL.sub("", text or "").split())[:limit]


def build_voucher_payload(
    ctx: CompanyContext, imp: BankImport, t: BankImportTransaction, bank_ledger: str, counter_ledger: str, auto_number: bool
) -> dict[str, Any]:
    """A statement row as a Tally voucher.

    Money out of the bank (debit)  -> Payment: Dr counter-ledger, Cr bank.
    Money into the bank (credit)   -> Receipt: Dr bank, Cr counter-ledger.
    The reference is unique per row and is what the Bridge matches on when it reconciles a lost reply.
    """
    is_payment = t.debit > 0
    amount = t.debit if is_payment else t.credit
    narration = _xml_safe(t.narration, 450)
    if t.cheque_reference:
        narration = f"{narration} | Chq {_xml_safe(t.cheque_reference, 30)}".strip(" |")
    return {
        "tally_company_guid": ctx.company.tally_guid,
        "tally_company_name": ctx.company.name,
        "voucher_type": t.voucher_type or ("Payment" if is_payment else "Receipt"),
        "date": t.txn_date.isoformat(),
        "reference": f"TE{imp.id.hex[:8].upper()}-{t.seq:05d}",
        "narration": narration,
        "auto_number": auto_number,
        "lines": [
            {"ledger": counter_ledger, "amount": format(amount, "f"), "is_debit": is_payment},
            {"ledger": bank_ledger, "amount": format(amount, "f"), "is_debit": not is_payment},
        ],
    }


async def _tally_ledger_names(ctx: CompanyContext) -> dict[str, str]:
    """casefolded name -> canonical name, read live from Tally through the Bridge."""
    try:
        resp = await execute_connector_command(
            str(ctx.connector_id),
            str(ctx.company.id),
            ACTION_LEDGER_LIST,
            {"tally_company_guid": ctx.company.tally_guid, "tally_company_name": ctx.company.name},
            timeout=get_settings().bank_import_query_timeout_seconds,
        )
    except ConnectorOffline:
        raise BankImportError(503, "The Tally connector is offline; posting needs it online.")
    except (CommandUncertain, ConnectorCommandFailed) as exc:
        msg = getattr(exc, "reason", None) or getattr(exc, "message", "")
        raise BankImportError(502, f"Could not read the ledger list from Tally: {msg}")
    return {x["name"].casefold(): x["name"] for x in (resp.get("payload") or {}).get("ledgers", [])}


async def _tally_voucher_type_names(ctx: CompanyContext) -> dict[str, str]:
    """casefolded name -> canonical active voucher type read from Tally through the Bridge."""
    try:
        resp = await execute_connector_command(
            str(ctx.connector_id),
            str(ctx.company.id),
            ACTION_MASTER_LIST,
            {"tally_company_guid": ctx.company.tally_guid, "tally_company_name": ctx.company.name, "kind": "voucher_type"},
            timeout=get_settings().bank_import_query_timeout_seconds,
        )
    except ConnectorOffline:
        raise BankImportError(503, "The Tally connector is offline; posting needs it online.")
    except (CommandUncertain, ConnectorCommandFailed) as exc:
        msg = getattr(exc, "reason", None) or getattr(exc, "message", "")
        raise BankImportError(502, f"Could not read voucher types from Tally: {msg}")
    rows = (resp.get("payload") or {}).get("rows", [])
    return {
        row["name"].casefold(): row["name"]
        for row in rows
        if row.get("name") and str(row.get("isactive") or "yes").strip().casefold() not in {"no", "false", "0"}
    }


async def post_import(
    session: AsyncSession,
    ctx: CompanyContext,
    import_id: uuid.UUID,
    *,
    auto_number: bool,
    acknowledge_balance_issues: bool,
) -> tuple[list[uuid.UUID], int]:
    imp = await get_import(session, ctx, import_id)
    _ensure_editable(imp)
    if not imp.bank_ledger_name:
        raise BankImportError(422, "Choose the bank ledger this statement belongs to before posting.")

    txns = await _load_txns(session, imp.id)
    jobs = await _job_states(session, [t.job_id for t in txns if t.job_id])
    if any(j.status in IN_FLIGHT_JOB_STATES for j in jobs.values()):
        raise BankImportError(409, "Posting for this import is already in progress.")
    # Approved rows that are not already posted / in doubt. A definitively FAILED earlier attempt may be posted again.
    candidates = [t for t in txns if t.review_status == "APPROVED" and not _locked(t, jobs)]
    if not candidates:
        raise BankImportError(409, "There is nothing to post: approve at least one transaction first.")

    # Skip transactions already posted from an overlapping statement; never let one duplicate
    # block unrelated approved rows or offer a batch-wide override that can repost everything.
    fps = fingerprints(txns)
    mine = {t.id for t in candidates}
    wanted = {fps[t.id] for t in candidates}
    dup_rows = (
        await session.execute(
            select(BankImportTransaction.posted_fingerprint)
            .join(BankImport, BankImport.id == BankImportTransaction.import_id)
            .join(SyncJob, SyncJob.id == BankImportTransaction.job_id)
            .where(
                BankImport.organization_id == imp.organization_id,
                BankImport.company_id == imp.company_id,
                func.lower(BankImport.bank_ledger_name) == imp.bank_ledger_name.casefold(),
                BankImportTransaction.posted_fingerprint.in_(wanted),
                BankImportTransaction.id.not_in(mine),
                SyncJob.status.in_(LIVE_JOB_STATES),
            )
        )
    ).scalars().all()
    duplicate_fingerprints = set(dup_rows)
    duplicates = {t.id for t in candidates if fps[t.id] in duplicate_fingerprints}
    skipped_duplicates = len(duplicates)
    candidates = [t for t in candidates if t.id not in duplicates]
    if not candidates:
        for t in txns:
            if t.id in duplicates:
                t.review_status = "SKIPPED"
        await session.commit()
        return [], skipped_duplicates

    problems: list[dict[str, Any]] = []

    def add(seq: int | None, code: str, message: str) -> None:
        problems.append({"seq": seq, "code": code, "message": message})

    # 1. Row-level problems.
    for t in candidates:
        for issue in row_issues(t, imp.bank_ledger_name):
            add(t.seq, "ROW_INVALID", issue)

    # 2. Balance chain.
    chain = check_balance_chain(imp, txns)
    if not chain.ok and not acknowledge_balance_issues:
        if not chain.verifiable:
            add(None, "BALANCE_UNVERIFIABLE", chain.note or "The extracted amounts cannot be cross-checked.")
        for m in chain.mismatches[:20]:
            add(m.seq, "BALANCE_MISMATCH", f"Running balance should be {m.expected} but the statement shows {m.reported}.")

    # 3. Every ledger must already exist in Tally (we use Tally's exact spelling).
    voucher_types: dict[str, str] = {}
    if not problems:  # only worth a round trip once the cheap checks pass
        known = await _tally_ledger_names(ctx)
        if imp.bank_ledger_name.casefold() not in known:
            add(None, "BANK_LEDGER_UNKNOWN", f"Bank ledger '{imp.bank_ledger_name}' does not exist in Tally.")
        for name in sorted({t.ledger_name.strip() for t in candidates if t.ledger_name.casefold() not in known}):
            rows = [t.seq for t in candidates if t.ledger_name.strip() == name]
            add(rows[0], "LEDGER_UNKNOWN", f"Ledger '{name}' does not exist in Tally (rows {rows[:10]}).")
        bank_name = known.get(imp.bank_ledger_name.casefold(), imp.bank_ledger_name)
        if any(t.voucher_type for t in candidates):
            voucher_types = await _tally_voucher_type_names(ctx)
            for t in candidates:
                if t.voucher_type and t.voucher_type.casefold() not in voucher_types:
                    add(
                        t.seq,
                        "VOUCHER_TYPE_UNKNOWN",
                        f"Voucher type '{t.voucher_type}' is not an active voucher type in Tally.",
                    )
    else:
        known, bank_name = {}, imp.bank_ledger_name

    if problems:
        raise BankImportError(422, "The import cannot be posted yet; fix the listed problems.", problems)

    # Persist one QUEUED job per row and link it, all before anything is sent.
    job_ids: list[uuid.UUID] = []
    for t in txns:
        if t.id in duplicates:
            t.review_status = "SKIPPED"
    for t in candidates:
        counter = known.get(t.ledger_name.strip().casefold(), t.ledger_name.strip())
        if t.voucher_type:
            t.voucher_type = voucher_types[t.voucher_type.casefold()]
        payload = build_voucher_payload(ctx, imp, t, bank_name, counter, auto_number)
        job = await create_command_job(
            session,
            user=ctx.user,
            connector_id=ctx.connector_id,
            company_id=ctx.company.id,
            action=ACTION_VOUCHER_CREATE,
            payload=payload,
        )
        t.job_id, t.posted_fingerprint = job.id, fps[t.id]
        job_ids.append(job.id)
    await session.commit()
    logger.info("bank import %s: %d vouchers queued, %d duplicates skipped", imp.id, len(job_ids), skipped_duplicates)
    _spawn(_dispatch_in_order(job_ids))
    return job_ids, skipped_duplicates


async def _dispatch_in_order(job_ids: list[uuid.UUID]) -> None:
    """Send the queued vouchers one at a time, in statement order.

    If one ends UNCERTAIN the batch halts: continuing to pile commands onto a Tally that may be hung (or that
    applied something we cannot see) is how duplicates and gaps happen. The remaining jobs were never sent, so they
    are failed definitively and can simply be posted again once the uncertain one is resolved.
    """
    for index, job_id in enumerate(job_ids):
        try:
            async with SessionLocal() as session:
                job = await session.get(SyncJob, job_id)
                if job is None:
                    continue
                job = await dispatch_job(session, job)
                halt = job.status == "UNCERTAIN"
        except Exception:
            logger.exception("dispatching job %s crashed; it will be recovered as UNCERTAIN if it was sent", job_id)
            halt = True
        if halt:
            async with SessionLocal() as session:
                for rest in job_ids[index + 1 :]:
                    await _transition(
                        session,
                        rest,
                        to="FAILED",
                        allowed_from=("QUEUED",),
                        error="Posting was halted because an earlier voucher in this batch has an unknown outcome. "
                        "Nothing was sent for this one; post it again once that is resolved.",
                    )
            return
