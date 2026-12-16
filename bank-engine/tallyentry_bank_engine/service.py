"""Application-facing service layer for TallyEntry bank statement imports."""
from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Callable
import hashlib
import json
import mimetypes
import uuid

from . import legacy_engine

SUPPORTED_EXTENSIONS = {".pdf", ".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp"}
MAX_UPLOAD_BYTES = 25 * 1024 * 1024


@dataclass
class BankTransaction:
    transaction_id: str
    date: str | None
    narration: str
    cheque_reference: str | None
    debit: str
    credit: str
    running_balance: str | None
    ledger_name: str = "Suspense"
    confidence_status: str = "needs_review"
    validation_messages: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        result = asdict(self)
        result["validation_messages"] = list(self.validation_messages)
        return result


@dataclass
class StatementResult:
    import_id: str
    source_filename: str
    source_sha256: str
    detected_bank: str | None
    bank_label: str | None
    bank_account_number: str | None
    opening_balance: str
    closing_balance: str | None
    transaction_count: int
    transactions: list[BankTransaction]
    warnings: list[str]

    def to_dict(self) -> dict[str, Any]:
        return {
            "import_id": self.import_id,
            "source_filename": self.source_filename,
            "source_sha256": self.source_sha256,
            "detected_bank": self.detected_bank,
            "bank_label": self.bank_label,
            "bank_account_number": self.bank_account_number,
            "opening_balance": self.opening_balance,
            "closing_balance": self.closing_balance,
            "transaction_count": self.transaction_count,
            "transactions": [t.to_dict() for t in self.transactions],
            "warnings": self.warnings,
        }


def _money(value: Any) -> Decimal:
    if value in (None, ""):
        return Decimal("0.00")
    try:
        return Decimal(str(value)).quantize(Decimal("0.01"))
    except (InvalidOperation, ValueError, TypeError):
        return Decimal("0.00")


def _date_string(value: Any) -> str | None:
    if value in (None, ""):
        return None
    if isinstance(value, datetime):
        return value.date().isoformat()
    if hasattr(value, "isoformat"):
        try:
            return value.isoformat()[:10]
        except Exception:
            pass
    raw = str(value).strip()
    # Retain parser's original date if it cannot be normalized safely.
    for fmt in ("%d/%m/%Y", "%d/%m/%y", "%d-%m-%Y", "%Y-%m-%d", "%d %b %Y"):
        try:
            return datetime.strptime(raw, fmt).date().isoformat()
        except ValueError:
            continue
    return raw


def _validate_transaction(raw: dict[str, Any], index: int) -> BankTransaction:
    messages: list[str] = []
    debit = _money(raw.get("Withdrawal", 0))
    credit = _money(raw.get("Deposit", 0))
    if debit < 0 or credit < 0:
        messages.append("Debit/credit amount is negative; verify the extracted direction.")
    if debit > 0 and credit > 0:
        messages.append("Both debit and credit are populated; verify this transaction.")
    if debit == 0 and credit == 0:
        messages.append("No debit or credit amount was extracted.")
    date_value = _date_string(raw.get("Date"))
    if not date_value:
        messages.append("Transaction date is missing or unreadable.")
    narration = str(raw.get("Narration") or "").strip()
    if not narration:
        messages.append("Narration is missing.")
    balance_raw = raw.get("Closing_Balance")
    balance = None if balance_raw in (None, "") else format(_money(balance_raw), ".2f")
    return BankTransaction(
        transaction_id=f"txn_{index + 1:06d}",
        date=date_value,
        narration=narration,
        cheque_reference=str(raw.get("Chq_Ref") or raw.get("Cheque_No") or "").strip() or None,
        debit=format(debit, ".2f"),
        credit=format(credit, ".2f"),
        running_balance=balance,
        ledger_name=str(raw.get("LedgerName") or "Suspense"),
        confidence_status="needs_review" if messages else "extracted_unverified",
        validation_messages=tuple(messages),
    )


def process_statement(
    file_path: str | Path,
    *,
    bank_key: str | None = None,
    pdf_password: str | None = None,
    progress_callback: Callable[[str], None] | None = None,
    max_upload_bytes: int = MAX_UPLOAD_BYTES,
) -> StatementResult:
    """Extract one PDF/image statement. Does not post anything to Tally."""
    path = Path(file_path)
    if not path.is_file():
        raise FileNotFoundError("Uploaded statement file was not found.")
    if path.suffix.lower() not in SUPPORTED_EXTENSIONS:
        raise ValueError(f"Unsupported file type: {path.suffix}. Upload PDF or an image.")
    size = path.stat().st_size
    if size <= 0:
        raise ValueError("The uploaded statement is empty.")
    if size > max_upload_bytes:
        raise ValueError(f"File exceeds the {max_upload_bytes // (1024 * 1024)} MB upload limit.")

    selected_bank = bank_key.upper() if bank_key else None
    if selected_bank and selected_bank not in legacy_engine.BANK_CONFIGS:
        raise ValueError(f"Unsupported bank key: {selected_bank}")
    detected_from_pdf = (
        legacy_engine.detect_bank_from_pdf(path, pdf_password=pdf_password)
        if path.suffix.lower() == ".pdf"
        else None
    )
    detected = detected_from_pdf or selected_bank
    if not detected:
        raise ValueError("Could not identify the bank. Supply a supported bank key explicitly.")

    config = legacy_engine.BANK_CONFIGS[detected]
    warnings: list[str] = []
    if selected_bank and detected_from_pdf and selected_bank != detected_from_pdf:
        selected_label = legacy_engine.BANK_CONFIGS[selected_bank].get("label", selected_bank)
        detected_label = config.get("label", detected)
        warnings.append(
            f"The selected bank ({selected_label}) did not match the PDF issuer ({detected_label}); "
            f"the statement was processed as {detected_label}."
        )
    account_number = legacy_engine.extract_bank_account_number(file_path, pdf_password=pdf_password)
    # The legacy parser uses floats internally. Convert to Decimal at the
    # application boundary; financial values in the API are serialized as strings.
    raw_transactions, opening_balance = legacy_engine.extract_transactions(
        str(path), config, progress_callback=progress_callback, pdf_password=pdf_password
    )
    transactions = [_validate_transaction(item, i) for i, item in enumerate(raw_transactions)]
    if not transactions:
        warnings.append("No transactions were extracted. Check the statement format or bank selection.")
    if any(t.confidence_status == "needs_review" for t in transactions):
        warnings.append("Some transactions have missing or conflicting fields and require manual review.")
    if path.suffix.lower() in {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp"}:
        warnings.append("Image/OCR extraction should be manually verified before accounting use.")

    closing = transactions[-1].running_balance if transactions else None
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    return StatementResult(
        import_id=f"bsi_{uuid.uuid4().hex}",
        source_filename=path.name,
        source_sha256=digest,
        detected_bank=detected,
        bank_label=config.get("label", detected),
        bank_account_number=account_number,
        opening_balance=format(_money(opening_balance), ".2f"),
        closing_balance=closing,
        transaction_count=len(transactions),
        transactions=transactions,
        warnings=warnings,
    )


def export_result_to_excel(result: StatementResult, output_path: str | Path, bank_account_name: str) -> Path:
    """Export extracted rows using the original workbook layout."""
    rows = []
    for txn in result.transactions:
        rows.append({
            "Date": txn.date or "",
            "Narration": txn.narration,
            "Withdrawal": float(_money(txn.debit)),
            "Deposit": float(_money(txn.credit)),
            "Closing_Balance": float(_money(txn.running_balance)) if txn.running_balance is not None else 0.0,
            "Chq_Ref": txn.cheque_reference or "",
            "LedgerName": txn.ledger_name,
        })
    legacy_engine.export_to_excel(
        rows, bank_account_name, str(output_path),
        opening_balance=float(_money(result.opening_balance)),
        bank_label=result.bank_label or "",
    )
    return Path(output_path)


def supported_banks() -> list[dict[str, str]]:
    return [
        {"key": key, "label": value.get("label", key), "default_ledger": value.get("default_ledger", "Suspense")}
        for key, value in legacy_engine.BANK_CONFIGS.items()
    ]
