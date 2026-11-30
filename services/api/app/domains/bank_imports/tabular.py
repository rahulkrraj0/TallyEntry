"""Parse CSV and Excel bank statements into the extraction engine's result shape."""

from __future__ import annotations

import csv
import io
import re
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any


_ALIASES = {
    "date": {"date", "transaction date", "txn date", "value date"},
    "narration": {"narration", "description", "particulars", "transaction details", "details", "remarks"},
    "reference": {"cheque no", "cheque number", "chq no", "reference", "reference no", "ref no", "instrument no"},
    "voucher_number": {"voucher no", "voucher number", "voucher id"},
    "voucher_type": {"voucher type"},
    "ledger": {"ledger", "ledger name", "account"},
    "debit": {"debit", "withdrawal", "withdrawals", "withdrawal amount", "withdrawal amt", "debit amount", "dr amount"},
    "credit": {"credit", "deposit", "deposits", "deposit amount", "deposit amt", "credit amount", "cr amount"},
    "amount": {"amount", "transaction amount"},
    "type": {"type", "transaction type", "dr cr", "dr/cr", "debit credit"},
    "balance": {"balance", "running balance", "closing balance", "available balance"},
    "opening_balance": {"opening balance", "opening bal"},
    "account_number": {"account number", "account no", "account no.", "a/c number", "a/c no", "account #"},
}
_NORMALIZE = re.compile(r"[^a-z0-9]+")
_AMOUNT_CLEAN = re.compile(r"^(?:₹|rs\.?\s*)", re.IGNORECASE)
_EXCEL_EPOCH = date(1899, 12, 30)


def _key(value: Any) -> str:
    return _NORMALIZE.sub(" ", str(value or "").strip().lower()).strip()


def _read_rows(path: Path) -> list[list[Any]]:
    if path.suffix.lower() == ".csv":
        data = path.read_bytes()
        if b"\x00" in data:
            raise ValueError("The CSV contains binary data and could not be read.")
        try:
            text = data.decode("utf-8-sig")
        except UnicodeDecodeError:
            try:
                text = data.decode("cp1252")
            except UnicodeDecodeError as exc:
                raise ValueError("Save the CSV as UTF-8 or Windows-1252 and try again.") from exc
        sample = text[:4096]
        try:
            dialect = csv.Sniffer().sniff(sample, delimiters=",;\t|")
        except csv.Error:
            dialect = csv.excel
        return [list(row) for row in csv.reader(io.StringIO(text), dialect)]

    try:
        from openpyxl import load_workbook
    except ImportError as exc:
        raise ValueError("Excel (.xlsx) import is not available on this server.") from exc
    try:
        workbook = load_workbook(path, read_only=True, data_only=True)
        try:
            return [list(row) for row in workbook.worksheets[0].iter_rows(values_only=True)]
        finally:
            workbook.close()
    except (OSError, ValueError, IndexError) as exc:
        raise ValueError("The Excel file could not be read. Save it as .xlsx and try again.") from exc


def _date(value: Any) -> tuple[str | None, str | None]:
    if value is None or value == "":
        return None, None
    if isinstance(value, datetime):
        return value.date().isoformat(), None
    if isinstance(value, date):
        return value.isoformat(), None
    if isinstance(value, (int, float)) and 1 <= value <= 2_958_465:
        return (_EXCEL_EPOCH + timedelta(days=int(value))).isoformat(), None

    raw = str(value).strip()
    for fmt in (
        "%Y-%m-%d",
        "%Y/%m/%d",
        "%d/%m/%Y",
        "%d-%m-%Y",
        "%d/%m/%y",
        "%d-%m-%y",
        "%d-%b-%Y",
        "%d %b %Y",
        "%m/%d/%Y",
    ):
        try:
            return datetime.strptime(raw, fmt).date().isoformat(), None
        except ValueError:
            continue
    return None, raw[:64]


def _amount(value: Any, *, allow_suffix: bool = False) -> Decimal:
    if value is None or (isinstance(value, str) and not value.strip()):
        return Decimal("0.00")
    if isinstance(value, (int, float, Decimal)):
        text = str(value)
    else:
        text = str(value).strip()
    text = _AMOUNT_CLEAN.sub("", text).replace(",", "").replace(" ", "")
    negative = text.startswith("(") and text.endswith(")")
    if negative:
        text = text[1:-1]
    suffix = ""
    if allow_suffix:
        match = re.search(r"(CR|DR)$", text, re.IGNORECASE)
        if match:
            suffix = match.group(1).upper()
            text = text[: match.start()]
    try:
        amount = Decimal(text)
    except InvalidOperation as exc:
        raise ValueError(f"Invalid amount '{value}'. Check the statement columns and values.") from exc
    if not amount.is_finite():
        raise ValueError("The statement contains an invalid amount.")
    if negative:
        amount = -amount
    if suffix == "DR":
        amount = -abs(amount)
    elif suffix == "CR":
        amount = abs(amount)
    return amount.quantize(Decimal("0.01"))


def _header(
    rows: list[list[Any]], column_mapping: dict[str, str] | None = None
) -> tuple[int, dict[str, int]]:
    mapped_headers = {
        _key(source_name): field
        for field, source_name in (column_mapping or {}).items()
    }
    for row_index, row in enumerate(rows[:30]):
        columns: dict[str, int] = {}
        for column_index, value in enumerate(row):
            key = _key(value)
            mapped_field = mapped_headers.get(key)
            if mapped_field:
                columns.setdefault(mapped_field, column_index)
            elif column_mapping is None:
                for field, names in _ALIASES.items():
                    if key in names and field not in columns:
                        columns[field] = column_index
        has_amount_columns = "debit" in columns or "credit" in columns
        has_typed_amount = "amount" in columns and "type" in columns
        if "date" in columns and "narration" in columns and (has_amount_columns or has_typed_amount):
            return row_index, columns
    raise ValueError(
        "Could not find statement columns. Include Date, Description/Narration, and Debit/Credit columns "
        "or an Amount column with a Type (Dr/Cr) column."
    )


def _parse_voucher_export(
    rows: list[list[Any]], header_index: int, columns: dict[str, int]
) -> dict[str, Any]:
    """Convert a two-ledger-per-voucher CSV export into one bank transaction per voucher."""
    grouped: dict[str, list[dict[str, Any]]] = {}
    for row_number, row in enumerate(rows[header_index + 1 :], start=header_index + 2):
        get = lambda field: row[columns[field]] if field in columns and columns[field] < len(row) else None
        voucher_number = str(get("voucher_number") or "").strip()
        if not voucher_number:
            if not any(str(value or "").strip() for value in row):
                continue
            raise ValueError(f"Row {row_number}: Voucher No is required.")
        voucher_type = str(get("voucher_type") or "").strip()
        ledger = str(get("ledger") or "").strip()
        if not voucher_type or not ledger:
            raise ValueError(f"Row {row_number}: Voucher Type and Ledger are required.")
        try:
            debit = abs(_amount(get("debit")))
            credit = abs(_amount(get("credit")))
            if (debit > 0) == (credit > 0):
                raise ValueError("each voucher line must contain either a debit or a credit")
        except ValueError as exc:
            raise ValueError(f"Row {row_number}: {exc}") from exc
        txn_date, raw_date = _date(get("date"))
        grouped.setdefault(voucher_number, []).append(
            {
                "voucher_type": voucher_type,
                "ledger": ledger,
                "debit": debit,
                "credit": credit,
                "date": txn_date or raw_date,
                "narration": str(get("narration") or "").strip(),
            }
        )

    transactions = []
    bank_ledgers: set[str] = set()
    for voucher_number, lines in grouped.items():
        if len(lines) != 2:
            raise ValueError(f"Voucher {voucher_number} has {len(lines)} ledger lines; exactly two are required.")
        types = {line["voucher_type"].casefold() for line in lines}
        dates = {line["date"] for line in lines}
        if len(types) != 1 or len(dates) != 1:
            raise ValueError(f"Voucher {voucher_number} has inconsistent type or date across its ledger lines.")
        voucher_type = lines[0]["voucher_type"]
        debit_lines = [line for line in lines if line["debit"] > 0]
        credit_lines = [line for line in lines if line["credit"] > 0]
        if len(debit_lines) != 1 or len(credit_lines) != 1 or debit_lines[0]["debit"] != credit_lines[0]["credit"]:
            raise ValueError(f"Voucher {voucher_number} is not balanced across its two ledger lines.")
        if voucher_type.casefold() == "receipt":
            bank_line, counter_line = debit_lines[0], credit_lines[0]
            credit, debit = bank_line["debit"], Decimal("0.00")
        elif voucher_type.casefold() == "payment":
            bank_line, counter_line = credit_lines[0], debit_lines[0]
            debit, credit = bank_line["credit"], Decimal("0.00")
        else:
            raise ValueError(
                f"Voucher {voucher_number} uses '{voucher_type}'. Only Payment and Receipt exports can be matched to a bank account."
            )
        bank_ledgers.add(bank_line["ledger"].casefold())
        transactions.append(
            {
                "date": lines[0]["date"],
                "narration": next((line["narration"] for line in lines if line["narration"]), ""),
                "debit": str(debit),
                "credit": str(credit),
                "running_balance": None,
                "ledger_name": counter_line["ledger"],
                "voucher_type": voucher_type,
                "cheque_reference": None,
                "confidence_status": "needs_review",
                "validation_messages": [] if lines[0]["date"] and lines[0]["date"][:4].isdigit() else [
                    "Date is missing or unreadable; set it before approving."
                ],
            }
        )
    if not transactions:
        raise ValueError("No bank vouchers were found.")
    if len(bank_ledgers) != 1:
        raise ValueError("A single bank ledger could not be identified across the vouchers.")
    bank_ledger_name = next(
        line["ledger"] for lines in grouped.values() for line in lines
        if line["ledger"].casefold() == next(iter(bank_ledgers))
    )
    account_number = _account_number(rows, header_index, columns)
    return {
        "detected_bank": None,
        "bank_label": None,
        "bank_ledger_name": bank_ledger_name,
        "bank_account_number": account_number,
        "opening_balance": None,
        "closing_balance": None,
        "warnings": [
            f"Imported {len(transactions)} Payment/Receipt vouchers from the CSV. Bank ledger '{bank_ledger_name}' was detected from voucher type and debit/credit direction; review the rows before posting."
        ],
        "transactions": transactions,
    }


def parse_statement(
    path: str | Path, column_mapping: dict[str, str] | None = None
) -> dict[str, Any]:
    """Read a CSV/XLSX statement and normalize standard or user-mapped columns."""
    rows = _read_rows(Path(path))
    return parse_statement_rows(rows, column_mapping)


def parse_statement_rows(
    rows: list[list[Any]], column_mapping: dict[str, str] | None = None
) -> dict[str, Any]:
    """Normalize CSV/XLSX/PDF table rows into bank transactions."""
    header_index, columns = _header(rows, column_mapping)
    if {"voucher_number", "voucher_type", "ledger", "debit", "credit"} <= columns.keys():
        return _parse_voucher_export(rows, header_index, columns)
    transactions = []
    account_number = _account_number(rows, header_index, columns)
    opening_balance = None

    for row_number, row in enumerate(rows[header_index + 1 :], start=header_index + 2):
        get = lambda field: row[columns[field]] if field in columns and columns[field] < len(row) else None
        date_value = get("date")
        narration_value = get("narration")
        amount_value = get("amount")
        debit_value = get("debit")
        credit_value = get("credit")
        balance_value = get("balance")
        opening_value = get("opening_balance")

        if opening_value is not None and str(opening_value).strip():
            opening_balance = _amount(opening_value, allow_suffix=True)
        raw_cells = [str(value or "").strip() for value in row]
        if not any(raw_cells):
            continue
        if date_value is None and not str(narration_value or "").strip() and amount_value is None and debit_value is None and credit_value is None:
            continue

        txn_date, raw_date = _date(date_value)
        narration = str(narration_value or "").strip()
        reference = str(get("reference") or "").strip() or None

        try:
            if "amount" in columns and "debit" not in columns and "credit" not in columns:
                amount = _amount(amount_value, allow_suffix=True)
                direction = str(get("type") or "").strip().upper()
                if direction in {"DR", "DEBIT", "WITHDRAWAL", "WITHDRAW", "W/D"}:
                    debit, credit = abs(amount), Decimal("0.00")
                elif direction in {"CR", "CREDIT", "DEPOSIT", "DEPOSITED"}:
                    debit, credit = Decimal("0.00"), abs(amount)
                elif amount < 0:
                    debit, credit = abs(amount), Decimal("0.00")
                else:
                    debit, credit = Decimal("0.00"), amount
            else:
                debit = abs(_amount(debit_value))
                credit = abs(_amount(credit_value))
                if debit and credit:
                    raise ValueError("both debit and credit are set")
            balance = _amount(balance_value, allow_suffix=True) if balance_value is not None and str(balance_value).strip() else None
        except ValueError as exc:
            raise ValueError(f"Row {row_number}: {exc}") from exc

        if not txn_date and not narration and debit == 0 and credit == 0:
            continue
        if debit == 0 and credit == 0:
            continue
        transactions.append(
            {
                "date": txn_date or raw_date,
                "narration": narration,
                "debit": str(debit),
                "credit": str(credit),
                "running_balance": str(balance) if balance is not None else None,
                "ledger_name": str(get("ledger") or "Suspense").strip()[:255],
                "voucher_type": str(get("voucher_type") or "").strip() or None,
                "cheque_reference": reference,
                "confidence_status": "needs_review",
                "validation_messages": [] if txn_date else ["Date is missing or unreadable; set it before approving."],
            }
        )
        if opening_balance is None and balance is not None and len(transactions) == 1:
            opening_balance = balance - credit + debit

    if not transactions:
        raise ValueError("No bank transactions were found. Check the statement headers and data rows.")

    closing_balance = next(
        (transaction["running_balance"] for transaction in reversed(transactions) if transaction["running_balance"] is not None),
        None,
    )
    return {
        "detected_bank": None,
        "bank_label": None,
        "bank_account_number": account_number,
        "opening_balance": str(opening_balance) if opening_balance is not None else None,
        "closing_balance": closing_balance,
        "warnings": ["CSV/Excel rows were imported as drafts. Review dates, debit/credit direction, and balances before posting."],
        "transactions": transactions,
    }


def parse_pdf_statement(
    path: str | Path, column_mapping: dict[str, str]
) -> dict[str, Any]:
    """Extract PDF tables and parse them using a user-defined header-to-field mapping."""
    try:
        import pdfplumber
    except ImportError as exc:
        raise ValueError("PDF table import is not available on this server.") from exc
    tables: list[list[Any]] = []
    try:
        with pdfplumber.open(path) as pdf:
            if len(pdf.pages) > 100:
                raise ValueError("PDF statements may contain at most 100 pages.")
            for page in pdf.pages:
                for table in page.extract_tables() or []:
                    tables.extend([[cell or "" for cell in row] for row in table if row])
    except ValueError:
        raise
    except Exception as exc:
        raise ValueError("The PDF could not be read. Check that it is not damaged or password-protected.") from exc
    if not tables:
        raise ValueError(
            "No table was detected in this PDF. Use a CSV/Excel export or a PDF with selectable table text."
        )
    return parse_statement_rows(tables, column_mapping)


def _account_number(rows: list[list[Any]], header_index: int, columns: dict[str, int]) -> str | None:
    if "account_number" not in columns:
        return None
    index = columns["account_number"]
    for row in rows[header_index + 1 :]:
        if index >= len(row):
            continue
        value = str(row[index] or "").strip()
        digits = re.sub(r"\D", "", value)
        if value and re.fullmatch(r"[0-9 -]{6,32}", value) and 6 <= len(digits) <= 20:
            return digits
    return None
