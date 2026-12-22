"""Turn uploaded Tally XML, Excel, CSV, or text-based PDF invoices into voucher DRAFTS with validation errors.

Nothing here talks to Tally. A draft with errors is shown to the user and never posted; a draft without errors can be posted
through the normal voucher job path. Anything the Bridge cannot post faithfully (stock lines, cancel/delete actions) is an ERROR,
never silently dropped, so a half-imported voucher can not slip through.
"""

import csv
from html.parser import HTMLParser
import io
import logging
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Any

from app.domains.documents.storage import DocumentError

MAX_ROWS = 20000
MAX_VOUCHERS = 2000
MAX_LINES = 200
CENT = Decimal("0.01")
MAX_PDF_PAGES = 100
MAX_PDF_TEXT_CHARS = 2_000_000
logger = logging.getLogger(__name__)


class _HtmlTableParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.tables: list[list[list[str]]] = []
        self._table: list[list[str]] | None = None
        self._row: list[str] | None = None
        self._cell: list[str] | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag = tag.casefold()
        if tag == "table":
            self._table = []
            self.tables.append(self._table)
        elif tag == "tr" and self._table is not None:
            self._row = []
            self._table.append(self._row)
        elif tag in {"td", "th"} and self._row is not None:
            self._cell = []

    def handle_data(self, data: str) -> None:
        if self._cell is not None:
            self._cell.append(data)

    def handle_endtag(self, tag: str) -> None:
        tag = tag.casefold()
        if tag in {"td", "th"} and self._row is not None and self._cell is not None:
            self._row.append(" ".join(" ".join(self._cell).split()))
            self._cell = None
        elif tag == "tr":
            self._row = None
        elif tag == "table":
            self._table = None


@dataclass
class Line:
    ledger: str
    amount: Decimal
    is_debit: bool
    is_party: bool = False
    bill_ref: str | None = None
    ledger_candidates: tuple[str, ...] | None = None
    is_inventory_accounting: bool = False


@dataclass
class InventoryLine:
    stock_item: str
    quantity: Decimal
    unit: str
    rate: Decimal
    amount: Decimal
    direction: str
    hsn_code: str = ""
    gst_rate: Decimal | None = None
    additional_description: str = ""
    accounting_ledger_candidates: tuple[str, ...] | None = None
    accounting_ledger: str | None = None
    product_code: str = ""


@dataclass
class Draft:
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
    lines: list[Line] = field(default_factory=list)
    inventory: list[InventoryLine] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)

    @property
    def debit(self) -> Decimal:
        return sum((l.amount for l in self.lines if l.is_debit), Decimal("0"))

    @property
    def credit(self) -> Decimal:
        return sum((l.amount for l in self.lines if not l.is_debit), Decimal("0"))


@dataclass
class Parsed:
    vouchers: list[Draft]
    warnings: list[str] = field(default_factory=list)


def validate(d: Draft) -> None:
    """Add every reason this draft cannot be posted to d.errors (the Bridge re-checks the same rules)."""
    if not d.voucher_type:
        d.errors.append("Voucher type is missing.")
    if d.date is None:
        d.errors.append("Date is missing or not understood.")
    if len(d.lines) < 2:
        d.errors.append("A voucher needs at least two ledger lines.")
    if len(d.lines) > MAX_LINES:
        d.errors.append(f"A voucher can have at most {MAX_LINES} lines.")
    if any(not l.ledger.strip() for l in d.lines):
        d.errors.append("A line has no ledger name.")
    if any(l.amount <= 0 or l.amount != l.amount.quantize(CENT) for l in d.lines):
        d.errors.append("Line amounts must be positive with at most 2 decimals.")
    if d.debit != d.credit:
        d.errors.append(f"Debit {d.debit} does not equal credit {d.credit}.")
    if sum(1 for l in d.lines if l.is_party) > 1:
        d.errors.append("A voucher can have only one party ledger line.")
    if any(not item.stock_item.strip() or item.quantity <= 0 or item.rate < 0 or item.amount <= 0 for item in d.inventory):
        d.errors.append("Stock item lines need an item name, positive quantity and amount, and a non-negative rate.")


# ====================================================================== Tally XML

_INVALID_CHAR_REF = re.compile(r"&#(\d+);")
_DTD = re.compile(r"<!\s*(DOCTYPE|ENTITY)", re.IGNORECASE)
_MASTER_TAGS = {"LEDGER", "GROUP", "STOCKITEM", "STOCKGROUP", "UNIT", "GODOWN", "COSTCENTRE", "COSTCATEGORY", "VOUCHERTYPE", "CURRENCY"}
_LEDGER_ENTRIES = ("ALLLEDGERENTRIES.LIST", "LEDGERENTRIES.LIST")
_STOCK_ENTRIES = ("ALLINVENTORYENTRIES.LIST", "INVENTORYENTRIES.LIST")


def _decode(data: bytes) -> str:
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16")
    if data.startswith(b"\xef\xbb\xbf"):
        return data.decode("utf-8-sig")
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        try:
            return data.decode("utf-16")
        except UnicodeDecodeError:
            raise DocumentError(422, "The XML file is not valid UTF-8 or UTF-16 text.")


def _strip_invalid_refs(text: str) -> str:
    """Tally emits references such as &#4; that XML 1.0 forbids; drop them (same as the Bridge does)."""
    def repl(m: re.Match) -> str:
        n = int(m.group(1))
        return "" if n < 32 and n not in (9, 10, 13) else m.group(0)
    return _INVALID_CHAR_REF.sub(repl, text)


def _tally_date(raw: str | None) -> date | None:
    try:
        return datetime.strptime((raw or "").strip(), "%Y%m%d").date()
    except ValueError:
        return None


def _money(d: Decimal) -> Decimal:
    """Two-decimal form when that loses nothing (100.1 -> 100.10); a value with more precision is left as it is so validation rejects it."""
    q = d.quantize(CENT)
    return q if q == d else d


def _dec(raw: str | None) -> Decimal | None:
    try:
        v = Decimal((raw or "").strip().replace(",", ""))
        return v if v.is_finite() else None
    except InvalidOperation:
        return None


def parse_tally_xml(data: bytes, name_hint: str) -> Parsed:
    text = _decode(data)
    if _DTD.search(text):
        raise DocumentError(422, "XML with a DOCTYPE or entity declarations is not accepted.")
    try:
        root = ET.fromstring(_strip_invalid_refs(text))
    except ET.ParseError:
        raise DocumentError(422, "The file is not well-formed XML.")

    out = Parsed(vouchers=[])
    masters = sum(1 for e in root.iter() if e.tag in _MASTER_TAGS and (e.get("NAME") is not None or e.find("NAME") is not None))
    if masters:
        out.warnings.append(f"{masters} master record(s) (ledgers, groups, stock ...) in the file are ignored; only vouchers are imported.")
    elems = list(root.iter("VOUCHER"))
    if len(elems) > MAX_VOUCHERS:
        raise DocumentError(422, f"The file has {len(elems)} vouchers; at most {MAX_VOUCHERS} can be imported at once.")

    for idx, v in enumerate(elems, start=1):
        def child(tag: str) -> str:
            e = v.find(tag)
            return (e.text or "").strip() if e is not None else ""
        number = child("VOUCHERNUMBER")
        d = Draft(
            index=idx, voucher_type=v.get("VCHTYPE") or child("VOUCHERTYPENAME"), date=_tally_date(child("DATE")),
            reference=child("REFERENCE") or number or f"XML-{name_hint}-{idx}", narration=child("NARRATION"),
        )
        action = (v.get("ACTION") or "Create").strip()
        if action.lower() != "create":
            d.errors.append(f"Voucher action '{action}' is not imported; only new vouchers can be created.")
        if any(v.find(tag) is not None and any((s.findtext("STOCKITEMNAME") or "").strip() for s in v.findall(tag)) for tag in _STOCK_ENTRIES):
            d.errors.append("The voucher has stock item lines, which the Bridge cannot post yet; entering it would drop the stock.")
        for tag in _LEDGER_ENTRIES:
            for e in v.findall(tag):
                amount = _dec(e.findtext("AMOUNT"))
                if amount is None:
                    d.errors.append(f"Ledger '{(e.findtext('LEDGERNAME') or '').strip()}' has an unreadable amount.")
                    continue
                if amount == 0:
                    continue
                bill = next((((b.findtext("NAME") or "").strip()) for b in e.findall("BILLALLOCATIONS.LIST") if (b.findtext("BILLTYPE") or "").strip() == "New Ref"), None)
                d.lines.append(Line(
                    ledger=(e.findtext("LEDGERNAME") or "").strip(), amount=_money(abs(amount)), is_debit=amount < 0,  # Tally: debit is negative
                    is_party=(e.findtext("ISPARTYLEDGER") or "").strip().lower() == "yes", bill_ref=bill or None,
                ))
        validate(d)
        out.vouchers.append(d)
    if not elems:
        out.warnings.append("No VOUCHER elements were found in the file.")
    return out


# ====================================================================== Excel / CSV

_ALIASES = {
    "date": {"date", "voucher date", "vch date"},
    "type": {"voucher type", "type", "vch type", "voucher_type"},
    "number": {"voucher no", "voucher no.", "voucher number", "vch no", "vch no.", "number", "reference", "ref", "ref no", "voucher_no"},
    "ledger": {"ledger", "ledger name", "account", "particulars", "ledger_name"},
    "debit": {"debit", "dr", "debit amount", "debit amt"},
    "credit": {"credit", "cr", "credit amount", "credit amt"},
    "narration": {"narration", "remarks", "description", "narr"},
}
_DATE_FORMATS = (
    "%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y", "%d-%b-%Y", "%d-%b-%y", "%d %b %Y", "%d.%m.%Y",
    "%d/%m/%y", "%d-%m-%y", "%d.%m.%y", "%d %b %y", "%Y%m%d",
)


def _cell_date(v: Any) -> date | None:
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    text = str(v or "").strip()
    for fmt in _DATE_FORMATS:               # day-first on purpose (Indian books); an ambiguous 03/04 is 3 April
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    return None


def _cell_amount(v: Any) -> tuple[Decimal | None, str | None]:
    """(value, error). Blank -> (0, None). Excel floats are converted through their shortest repr, then must be a whole number of paise."""
    if v is None or (isinstance(v, str) and not v.strip()):
        return Decimal("0"), None
    try:
        d = Decimal(repr(v)) if isinstance(v, float) else Decimal(str(v).strip().replace(",", ""))
    except InvalidOperation:
        return None, f"'{v}' is not a number"
    if not d.is_finite():
        return None, f"'{v}' is not a number"
    if d < 0:
        return None, "negative amounts are not allowed (use the other side)"
    if d != d.quantize(CENT):
        return None, f"'{v}' has more than 2 decimals"
    return _money(d), None


def _trim_sheet_rows(rows: list[list[Any]]) -> list[list[Any]]:
    end = len(rows)
    while end > 0 and not any(str(cell or "").strip() for cell in rows[end - 1]):
        end -= 1
    return rows[:end]


def _read_excel_sheets(data: bytes, filename: str) -> list[tuple[str, list[list[Any]]]]:
    extension = filename.lower().rsplit(".", 1)[-1]
    if extension == "xls" and not data.startswith(b"PK\x03\x04"):
        html_head = data.lstrip()[:32].lower()
        if html_head.startswith((b"<html", b"<!doctype html")):
            try:
                parser = _HtmlTableParser()
                parser.feed(data.decode("utf-8-sig", errors="replace"))
                if not parser.tables:
                    raise ValueError("The HTML workbook contains no tables.")
                return [
                    (f"Table {index}", _trim_sheet_rows(rows)[:MAX_ROWS + 1])
                    for index, rows in enumerate(parser.tables, start=1)
                ]
            except Exception as exc:
                logger.exception("Could not read HTML Excel workbook %s", filename)
                raise DocumentError(422, "The .xls file is HTML without a readable table. Download an Excel workbook and try again.") from exc
        try:
            import xlrd
        except ImportError as exc:
            raise DocumentError(503, "Legacy Excel import needs the 'xlrd' package on the server.") from exc
        try:
            workbook = xlrd.open_workbook(file_contents=data, on_demand=True)
            sheets = []
            for sheet_index in range(workbook.nsheets):
                sheet = workbook.sheet_by_index(sheet_index)
                rows: list[list[Any]] = []
                blank_streak = 0
                non_empty_seen = False
                non_empty_count = 0
                for row_index in range(sheet.nrows):
                    row = []
                    has_value = False
                    for cell in sheet.row(row_index):
                        if cell.ctype == xlrd.XL_CELL_DATE:
                            row.append(xlrd.xldate_as_datetime(cell.value, workbook.datemode))
                            has_value = True
                        elif cell.ctype in {xlrd.XL_CELL_EMPTY, xlrd.XL_CELL_BLANK, xlrd.XL_CELL_ERROR}:
                            row.append(None)
                        else:
                            row.append(cell.value)
                            if str(cell.value or "").strip():
                                has_value = True
                    if has_value:
                        non_empty_seen = True
                        blank_streak = 0
                        non_empty_count += 1
                    elif non_empty_seen:
                        blank_streak += 1
                        if blank_streak >= 300:
                            break
                    rows.append(row)
                    if non_empty_count > MAX_ROWS:
                        break
                sheets.append((sheet.name, _trim_sheet_rows(rows)))
            workbook.release_resources()
            return sheets
        except DocumentError:
            raise
        except Exception as exc:
            logger.exception("Could not read legacy Excel workbook %s", filename)
            raise DocumentError(422, "The workbook could not be read. Upload a valid .xls file and try again.") from exc

    try:
        from openpyxl import load_workbook
    except ImportError as exc:
        raise DocumentError(503, "Excel import needs the 'openpyxl' package on the server.") from exc
    try:
        workbook = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
        try:
            sheets: list[tuple[str, list[list[Any]]]] = []
            for sheet in workbook.worksheets:
                rows = []
                blank_streak = 0
                non_empty_seen = False
                non_empty_count = 0
                for raw_row in sheet.iter_rows(values_only=True):
                    row = list(raw_row)
                    if any(str(cell or "").strip() for cell in row):
                        non_empty_seen = True
                        blank_streak = 0
                        non_empty_count += 1
                    elif non_empty_seen:
                        blank_streak += 1
                        if blank_streak >= 300:
                            break
                    rows.append(row)
                    if non_empty_count > MAX_ROWS:
                        break
                sheets.append((sheet.title, _trim_sheet_rows(rows)))
            return sheets
        finally:
            workbook.close()
    except Exception as exc:
        logger.exception("Could not read Excel workbook %s", filename)
        raise DocumentError(422, "The workbook could not be read. Upload a valid .xlsx file and try again.") from exc


def _read_rows(data: bytes, filename: str) -> list[list[Any]]:
    if filename.lower().endswith(".csv"):
        text = data.decode("utf-8-sig", errors="replace")
        try:
            dialect = csv.Sniffer().sniff(text[:4096], delimiters=",;\t")
        except csv.Error:
            dialect = csv.excel
        return [list(r) for r in csv.reader(io.StringIO(text), dialect)]
    sheets = _read_excel_sheets(data, filename)
    if not sheets:
        raise DocumentError(422, "The workbook has no worksheets.")
    return sheets[0][1]


def _header_key(value: Any) -> str:
    text = str(value or "").strip().lower().replace("\n", " ")
    text = re.sub(r"\([^)]*\)", " ", text)
    text = re.sub(r"\b(optional|inr|per)\b", " ", text)
    return re.sub(r"[^a-z0-9]+", " ", text).strip()


def _template_amount(value: Any, row: int, field: str, *, places: int = 2, round_extra: bool = False) -> Decimal:
    if value is None or (isinstance(value, str) and not value.strip()):
        return Decimal("0")
    try:
        amount = Decimal(repr(value)) if isinstance(value, float) else Decimal(str(value).strip().replace(",", ""))
    except InvalidOperation:
        raise ValueError(f"Row {row}: {field} '{value}' is not a number.")
    if not amount.is_finite() or amount < 0:
        raise ValueError(f"Row {row}: {field} must be a non-negative number.")
    quantum = Decimal(1).scaleb(-places)
    if not round_extra and amount != amount.quantize(quantum):
        raise ValueError(f"Row {row}: {field} has more than {places} decimal places.")
    return amount.quantize(quantum, rounding=ROUND_HALF_UP)


def _vouchrit_columns(header: list[Any]) -> dict[str, int]:
    columns: dict[str, int] = {}
    for index, cell in enumerate(header):
        key = _header_key(cell)
        name = None
        if key in {"gstin", "gstin gstn", "gstin urc gstn"}:
            name = "gstin"
        elif key == "party name":
            name = "party"
        elif "original invoice number" in key:
            name = "original_number"
        elif "original invoice date" in key:
            name = "original_date"
        elif "invoice number" in key or "credit note number" in key or "debit note number" in key:
            name = "number"
        elif "date" in key and ("invoice" in key or "note" in key):
            name = "date"
        elif key == "place of supply":
            name = "place"
        elif key == "stock item description":
            name = "stock_item"
        elif key == "hsn code":
            name = "hsn"
        elif key in {"product code", "item code", "part no", "part number", "sku"}:
            name = "product_code"
        elif key == "rate":
            name = "rate"
        elif key == "quantity" or key.startswith("quantity "):
            name = "quantity"
        elif key == "uom":
            name = "unit"
        elif key == "gst rate" or key.startswith("gst rate "):
            name = "gst_rate"
        elif key == "taxable amount":
            name = "taxable"
        elif key in {"igst", "cgst", "sgst", "cess", "vat", "tcs"}:
            name = key
        elif key.startswith("narrations") or key == "narration":
            name = "narration"
        elif key == "particulars":
            name = "particulars"
        elif key == "stock additional description":
            name = "additional_description"
        if name and name not in columns:
            columns[name] = index
    return columns


def _parse_journal_template(rows: list[list[Any]], header_at: int, filename: str, name_hint: str) -> Parsed:
    header = rows[header_at]
    normalized = [_header_key(value) for value in header]
    reference_col = next((i for i, key in enumerate(normalized) if key == "reference no invoice no"), None)
    date_col = next((i for i, key in enumerate(normalized) if key == "date"), None)
    narration_col = next((i for i, key in enumerate(normalized) if key == "narration"), None)
    debit_pairs: list[tuple[int, int]] = []
    credit_pairs: list[tuple[int, int]] = []
    for i, value in enumerate(header):
        raw = str(value or "").strip().lower()
        match = re.fullmatch(r"particulars\s+(\d+)\s*\(debit\)", raw)
        if match and i + 1 < len(header):
            debit_pairs.append((i, i + 1))
        match = re.fullmatch(r"particulars\s+(\d+)\s*\(credit\)", raw)
        if match and i + 1 < len(header):
            credit_pairs.append((i, i + 1))
    if reference_col is None or date_col is None or not debit_pairs or not credit_pairs:
        raise DocumentError(422, "The journal template headers are incomplete. Keep the Reference, Date, Debit, and Credit columns unchanged.")

    out = Parsed(vouchers=[])
    for row_number, row in enumerate(rows[header_at + 1:], start=header_at + 2):
        if not any(str(value or "").strip() for value in row):
            continue
        draft = Draft(
            index=len(out.vouchers) + 1, voucher_type="Journal",
            date=_cell_date(row[date_col] if date_col < len(row) else None),
            reference=str(row[reference_col] if reference_col < len(row) and row[reference_col] is not None else "").strip()
            or f"XLS-{name_hint}-{len(out.vouchers) + 1}",
            narration=str(row[narration_col] if narration_col is not None and narration_col < len(row) else "").strip(),
        )
        for pairs, is_debit in ((debit_pairs, True), (credit_pairs, False)):
            for ledger_col, amount_col in pairs:
                ledger = str(row[ledger_col] if ledger_col < len(row) and row[ledger_col] is not None else "").strip()
                raw_amount = row[amount_col] if amount_col < len(row) else None
                if not ledger and (raw_amount is None or not str(raw_amount).strip()):
                    continue
                amount, amount_error = _cell_amount(raw_amount)
                if amount_error:
                    draft.errors.append(f"Row {row_number}: amount {amount_error}.")
                    continue
                assert amount is not None
                if not ledger or amount == 0:
                    draft.errors.append(f"Row {row_number}: debit and credit particulars need both a ledger and a positive amount.")
                    continue
                draft.lines.append(Line(ledger=ledger, amount=amount, is_debit=is_debit))
        validate(draft)
        out.vouchers.append(draft)
        if len(out.vouchers) > MAX_VOUCHERS:
            raise DocumentError(422, f"The sheet has more than {MAX_VOUCHERS} vouchers; split the file.")
    return out


def _template_type(
    filename: str, rows: list[list[Any]], header: list[Any], default_type: str | None = None
) -> str:
    text = " ".join(str(value or "") for row in rows[:2] for value in row).casefold()
    filename = filename.casefold()
    header_text = " ".join(str(value or "") for value in header).casefold()
    if "credit note number" in header_text:
        return "Credit Note"
    if "debit note number" in header_text:
        return "Debit Note"
    normalized_name = re.sub(r"[-_]+", " ", filename)
    if "purchase data" in text or re.search(r"\bpurchase\b", normalized_name):
        return "Purchase"
    if "sales data" in text or re.search(r"\bsales?\b", normalized_name):
        return "Sales"
    if default_type in {"Sales", "Purchase", "Credit Note", "Debit Note"}:
        return default_type
    return "Sales"


_MAIN_LEDGER_CANDIDATES = {
    "Sales": ("Sales Account", "Sales"),
    "Purchase": ("Purchase Account", "Purchases", "Purchase"),
    "Credit Note": ("Sales Returns", "Sales Return", "Sales Return Account"),
    "Debit Note": ("Purchase Returns", "Purchase Return", "Purchase Return Account"),
}
_TAX_NAMES = ("igst", "cgst", "sgst", "cess", "vat", "tcs")


def _tax_candidates(voucher_type: str, tax: str) -> tuple[str, ...]:
    input_tax = voucher_type in {"Purchase", "Debit Note"}
    label = tax.upper()
    prefixes = ("Input", "Purchase Input") if input_tax else ("Output", "Sales Output")
    return tuple(name for prefix in prefixes for name in (f"{prefix} {label}",)) + (label, f"{label} {'Input' if input_tax else 'Output'}")


def _parse_vouchrit_template(
    rows: list[list[Any]], header_at: int, filename: str, name_hint: str, default_type: str | None = None,
) -> Parsed:
    header = rows[header_at]
    columns = _vouchrit_columns(header)
    missing = [field for field in ("party", "number", "date") if field not in columns]
    if missing:
        raise DocumentError(422, f"The invoice template is missing required column(s): {', '.join(missing)}.")
    voucher_type = _template_type(filename, rows, header, default_type)
    itemized = "stock_item" in columns
    if "taxable" not in columns:
        raise DocumentError(422, "The invoice template has no Taxable Amount column.")

    out = Parsed(vouchers=[])
    current: Draft | None = None
    current_key: tuple[Any, ...] | None = None
    totals: dict[str, Decimal] = {}
    explicit_totals: dict[str, Decimal] = {}
    has_template_metadata = any(field in columns for field in (
        "gstin", "place", "hsn", "product_code", "gst_rate", "additional_description"
    ))
    rounded_fractional_tax = False

    def finish() -> None:
        nonlocal current, current_key, totals, explicit_totals
        if current is None:
            return
        main_candidates = _MAIN_LEDGER_CANDIDATES[voucher_type]
        taxable_amount = totals.pop("taxable", Decimal("0"))
        taxes = {tax: totals.pop(tax, Decimal("0")) for tax in _TAX_NAMES}
        explicit_particulars = {ledger: amount for ledger, amount in explicit_totals.items() if amount}
        main_amount = Decimal("0") if explicit_particulars else taxable_amount
        total = taxable_amount + sum(taxes.values(), Decimal("0"))
        if voucher_type in {"Sales", "Purchase"}:
            main_is_debit = voucher_type == "Purchase"
            party_is_debit = voucher_type == "Sales"
            for explicit, amount in explicit_particulars.items():
                if amount:
                    current.lines.append(Line(explicit, amount, main_is_debit, is_inventory_accounting=itemized))
            if main_amount:
                current.lines.append(Line(main_candidates[0], main_amount, main_is_debit, ledger_candidates=main_candidates,
                                          is_inventory_accounting=bool(current.inventory)))
            for tax, amount in taxes.items():
                if amount:
                    current.lines.append(Line(_tax_candidates(voucher_type, tax)[0], amount, voucher_type == "Purchase",
                                              ledger_candidates=_tax_candidates(voucher_type, tax)))
        elif voucher_type == "Credit Note":
            for explicit, amount in explicit_particulars.items():
                current.lines.append(Line(explicit, amount, True))
            if main_amount:
                current.lines.append(Line(main_candidates[0], main_amount, True, ledger_candidates=main_candidates))
            for tax, amount in taxes.items():
                if amount:
                    candidates = _tax_candidates(voucher_type, tax)
                    current.lines.append(Line(candidates[0], amount, True, ledger_candidates=candidates))
            party_is_debit = False
        else:
            for explicit, amount in explicit_particulars.items():
                current.lines.append(Line(explicit, amount, False))
            if main_amount:
                current.lines.append(Line(main_candidates[0], main_amount, False, ledger_candidates=main_candidates))
            for tax, amount in taxes.items():
                if amount:
                    candidates = _tax_candidates(voucher_type, tax)
                    current.lines.append(Line(candidates[0], amount, False, ledger_candidates=candidates))
            party_is_debit = True
        if total:
            current.lines.append(Line(current.party, total, party_is_debit, is_party=True))
        validate(current)
        out.vouchers.append(current)
        current = None
        current_key = None
        totals = {}
        explicit_totals = {}

    for row_number, row in enumerate(rows[header_at + 1:], start=header_at + 2):
        if not any(str(value or "").strip() for value in row):
            continue

        def get(field: str) -> Any:
            index = columns.get(field)
            return row[index] if index is not None and index < len(row) else None

        number = str(get("number") or "").strip()
        party = str(get("party") or "").strip()
        when = _cell_date(get("date"))
        key = (voucher_type, number, when, party)
        if current is None or key != current_key:
            finish()
            if len(out.vouchers) >= MAX_VOUCHERS:
                raise DocumentError(422, f"The sheet has more than {MAX_VOUCHERS} vouchers; split the file.")
            current = Draft(
                index=len(out.vouchers) + 1, voucher_type=voucher_type, date=when,
                reference=number or f"XLS-{name_hint}-{len(out.vouchers) + 1}",
                narration=str(get("narration") or "").strip(),
                party=party,
                supplier_reference=number if voucher_type == "Purchase" else None,
                gstin=str(get("gstin") or "").strip(),
                place_of_supply=str(get("place") or "").strip(),
                original_reference=str(get("original_number") or "").strip(),
                original_date=_cell_date(get("original_date")),
            )
            current_key = key
        elif not current.narration and get("narration"):
            current.narration = str(get("narration")).strip()
        if not number:
            current.errors.append(f"Row {row_number}: invoice or note number is required.")
        if not party:
            current.errors.append(f"Row {row_number}: party name is required.")
        if current.date is None:
            current.errors.append(f"Row {row_number}: invoice or note date is missing or not understood.")

        row_values: dict[str, Decimal] = {}
        for field in ("taxable", *_TAX_NAMES):
            try:
                raw_amount = get(field)
                if field != "taxable" and raw_amount not in (None, ""):
                    raw_decimal = Decimal(repr(raw_amount)) if isinstance(raw_amount, float) else Decimal(str(raw_amount).strip().replace(",", ""))
                    if raw_decimal.is_finite() and raw_decimal != raw_decimal.quantize(CENT):
                        rounded_fractional_tax = True
                row_values[field] = _template_amount(
                    raw_amount, row_number, field.title(), round_extra=field != "taxable",
                )
            except ValueError as exc:
                current.errors.append(str(exc))
                row_values[field] = Decimal("0")
            except InvalidOperation:
                current.errors.append(f"Row {row_number}: {field.title()} is not a number.")
                row_values[field] = Decimal("0")
        if row_values["taxable"] <= 0:
            current.errors.append(f"Row {row_number}: Taxable Amount must be positive.")
        totals["taxable"] = totals.get("taxable", Decimal("0")) + row_values["taxable"]
        for tax in _TAX_NAMES:
            totals[tax] = totals.get(tax, Decimal("0")) + row_values[tax]

        particulars = str(get("particulars") or "").strip()
        if particulars:
            explicit_totals[particulars] = explicit_totals.get(particulars, Decimal("0")) + row_values["taxable"]
        if itemized:
            stock_item = str(get("stock_item") or "").strip()
            if not stock_item:
                current.errors.append(f"Row {row_number}: Stock Item Description is required.")
            else:
                try:
                    quantity = _template_amount(get("quantity"), row_number, "Quantity", places=4)
                    rate = _template_amount(get("rate"), row_number, "Rate", places=4)
                    amount = row_values["taxable"]
                    if quantity <= 0 or rate <= 0:
                        raise ValueError(f"Row {row_number}: Quantity and Rate must be positive for stock items.")
                    raw_gst_rate = get("gst_rate")
                    gst_rate = None
                    if raw_gst_rate not in (None, ""):
                        gst_rate = Decimal(str(raw_gst_rate).strip().replace(",", ""))
                        if not gst_rate.is_finite() or not Decimal("0") <= gst_rate <= Decimal("100"):
                            raise ValueError(f"Row {row_number}: GST Rate must be between 0 and 100.")
                    current.inventory.append(InventoryLine(
                        stock_item=stock_item, quantity=quantity, unit=str(get("unit") or "").strip(),
                        rate=rate, amount=amount, direction="out" if voucher_type in {"Sales", "Debit Note"} else "in",
                        hsn_code=str(get("hsn") or "").strip(),
                        product_code=str(get("product_code") or "").strip(),
                        gst_rate=gst_rate,
                        additional_description=str(get("additional_description") or "").strip(),
                        accounting_ledger_candidates=(particulars,) if particulars else _MAIN_LEDGER_CANDIDATES[voucher_type],
                    ))
                except ValueError as exc:
                    current.errors.append(str(exc))
                except InvalidOperation:
                    current.errors.append(f"Row {row_number}: GST Rate is not a number.")
    finish()
    if has_template_metadata:
        out.warnings.append(
            "The template's GSTIN, place of supply, original invoice details, HSN/GST rates, and stock additional descriptions are shown for review where applicable; they do not override Tally master GST settings."
        )
    if rounded_fractional_tax:
        out.warnings.append("Tax amounts with fractions of a paisa were rounded to two decimal places using half-up rounding.")
    return out


def _parse_tax_invoice_workbook(
    rows: list[list[Any]], name_hint: str, sales_party_ledger: str | None,
) -> Parsed | None:
    headers: list[int] = []
    for i, row in enumerate(rows):
        labels = [_header_key(value) for value in row]
        if any("taxinvoice no" in label for label in labels) and any("date of tax" in label for label in labels):
            headers.append(i)
    if not headers:
        return None

    def cell(row: list[Any], index: int) -> Any:
        return row[index] if index < len(row) else None

    def text(value: Any) -> str:
        if value is None:
            return ""
        if isinstance(value, float) and value.is_integer():
            return str(int(value))
        return str(value).strip()

    out = Parsed(vouchers=[])
    for section_index, header_at in enumerate(headers):
        next_header = headers[section_index + 1] if section_index + 1 < len(headers) else len(rows)
        prior_header = headers[section_index - 1] + 1 if section_index else 0
        header_width = max((len(row) for row in rows[header_at:min(next_header, header_at + 4)]), default=0)
        section_columns: dict[str, int] = {}
        for column in range(header_width):
            label = _header_key(" ".join(
                text(row[column]) if column < len(row) else ""
                for row in rows[header_at:min(next_header, header_at + 4)]
            ))
            if "taxinvoice no" in label:
                section_columns.setdefault("number", column)
            elif "date of tax" in label or "date of invoice" in label:
                section_columns.setdefault("date", column)
            if "name and address" in label:
                section_columns.setdefault("party", column)
            if "gstin" in label or "gsttin" in label:
                section_columns.setdefault("gstin", column)
            if ("taxable" in label and "value" in label) or "value of goods" in label:
                section_columns.setdefault("taxable", column)
            if "igst" in label and "rate" not in label.split():
                section_columns.setdefault("igst", column)
            if "cgst" in label and "rate" not in label.split():
                section_columns.setdefault("cgst", column)
            if ("sgst" in label or "sgct" in label) and "rate" not in label.split():
                section_columns.setdefault("sgst", column)
            if "total" in label and "amount" in label and "taxinvoice" in label:
                section_columns.setdefault("invoice_total", column)
            if any(code_label in label for code_label in (
                "product code", "item code", "part no", "part number", "sku",
            )):
                section_columns.setdefault("product_code", column)
            if label.strip() in {"name", "item name", "description of goods", "description"}:
                section_columns.setdefault("item", column)
            if "hsn" in label:
                section_columns.setdefault("hsn", column)
            if "quantity" in label:
                section_columns.setdefault("quantity", column)
        dynamic_columns = {"number", "date", "party", "taxable"} <= section_columns.keys()
        columns = {
            "party": 0, "gstin": 2, "number": 3, "date": 4, "item": 5,
            "hsn": 6, "quantity": 7, "taxable": 8, "igst": 9, "cgst": 10,
            "sgst": 11, "invoice_total": 12, "product_code": 13,
        }
        columns.update(section_columns)
        legacy_columns = {
            "party": 0, "gstin": 2, "number": 3, "date": 4, "taxable": 8,
            "igst": 9, "cgst": 10, "sgst": 11, "invoice_total": 12,
        }
        defer_invoice_total_check = (
            dynamic_columns
            and "invoice_total" in section_columns
            and any(columns[field] != legacy_columns[field] for field in legacy_columns)
        )
        unit_hint = ""
        for unit_row in rows[header_at + 1:min(next_header, header_at + 8)]:
            candidate = text(cell(unit_row, columns["quantity"]))
            if (
                candidate
                and candidate.casefold() != "item"
                and not any(word in candidate.casefold() for word in ("quantity", "measure"))
                and not text(cell(unit_row, 3))
                and _cell_date(cell(unit_row, 4)) is None
                and cell(unit_row, 8) in (None, "")
            ):
                unit_hint = candidate
                break

        owner_name = ""
        owner_gstin = ""
        for row in rows[prior_header:header_at]:
            name_candidate = text(cell(row, 3))
            if name_candidate.casefold().startswith(("m/s", "ms ", "m/s ")):
                owner_name = name_candidate
            label = text(cell(row, 0)).casefold()
            if "gstin" in label or re.search(r"\btin\b", label):
                owner_gstin = next(
                    (text(value) for value in row[1:] if text(value) and text(value).casefold() not in {"gstin", "tin"}),
                    owner_gstin,
                )

        title = " ".join(
            text(cell(row, column))
            for row in rows[max(prior_header, header_at - 5):header_at]
            for column in range(min(len(row), 8))
        ).casefold()
        voucher_type = "Purchase" if "purchase" in title else "Sales" if "sale" in title else ""
        if not voucher_type:
            raise DocumentError(422, f"Could not determine whether invoice section {section_index + 1} is Sales or Purchase.")

        section_output_start = len(out.vouchers)
        last_draft: Draft | None = None
        for row_number in range(header_at + 1, next_header):
            row = rows[row_number]
            if not any(text(value) for value in row):
                last_draft = None
                continue
            number = text(cell(row, columns["number"]))
            when = _cell_date(cell(row, columns["date"]))
            taxable = cell(row, columns["taxable"])
            try:
                taxable_value = _template_amount(taxable, row_number + 1, "Taxable", round_extra=False)
            except (ValueError, InvalidOperation):
                last_draft = None
                continue
            # The printed form has several header rows after the detected column labels.
            if taxable_value <= 0:
                last_draft = None
                continue

            source_party = text(cell(row, columns["party"]))
            row_party = source_party if voucher_type == "Purchase" else (sales_party_ledger or "").strip()
            row_gstin = text(cell(row, columns["gstin"]))
            is_b2c = row_gstin.casefold() == "b2c"
            if voucher_type == "Sales":
                row_party = (sales_party_ledger or "").strip() if is_b2c else source_party
            row_place_of_supply = text(cell(row, 0)) if voucher_type == "Sales" else ""
            if voucher_type == "Sales" and dynamic_columns:
                row_place_of_supply = source_party if is_b2c else ""
            has_item_details = any(text(cell(row, columns[field])) for field in ("item", "hsn", "quantity"))
            if not number and when is None and not source_party and not (last_draft and has_item_details):
                last_draft = None
                continue
            same_party = last_draft is not None and (
                not row_party or row_party.casefold() == last_draft.party.casefold()
            )
            same_place = last_draft is not None and (
                not row_place_of_supply or row_place_of_supply.casefold() == last_draft.place_of_supply.casefold()
            )
            same_date = last_draft is not None and (when is None or when == last_draft.date)
            same_number = last_draft is not None and bool(number) and number.casefold() == last_draft.reference.casefold()
            continuation = bool(
                last_draft and same_party and same_place and same_date
                and (same_number or (not number and has_item_details))
            )

            index = len(out.vouchers) + 1
            party = row_party or (last_draft.party if continuation and last_draft else "")
            if continuation and last_draft:
                when = when or last_draft.date
                row_place_of_supply = row_place_of_supply or last_draft.place_of_supply
            draft = Draft(
                index=index,
                voucher_type=voucher_type,
                date=when,
                reference=number or (last_draft.reference if continuation and last_draft else f"XLS-{name_hint}-{index}"),
                narration=f"{voucher_type} invoice {number or (last_draft.reference if continuation and last_draft else '')}".strip(),
                party=party,
                supplier_reference=(number or (last_draft.supplier_reference if continuation and last_draft else None)) if voucher_type == "Purchase" else None,
                gstin=(row_gstin if not is_b2c else "") or (last_draft.gstin if continuation and last_draft else ""),
                place_of_supply=row_place_of_supply,
                source_company_name=owner_name,
                source_company_gstin=owner_gstin,
                requires_party_ledger=voucher_type == "Sales" and not bool(row_party),
            )
            if not number and not continuation:
                draft.errors.append(f"Row {row_number + 1}: invoice number is missing.")
            if when is None:
                draft.errors.append(f"Row {row_number + 1}: invoice date is missing or not understood.")
            if voucher_type == "Purchase" and not draft.party:
                draft.errors.append(f"Row {row_number + 1}: supplier name is missing.")
            if voucher_type == "Sales" and not draft.party:
                draft.errors.append("Select a Tally party ledger for B2C sales before checking or posting.")

            fields = (
                ("taxable", columns["taxable"]), ("igst", columns["igst"]),
                ("cgst", columns["cgst"]), ("sgst", columns["sgst"]),
            )
            amounts: dict[str, Decimal] = {}
            for field_name, column in fields:
                try:
                    amounts[field_name] = _template_amount(cell(row, column), row_number + 1, field_name.title(), round_extra=field_name != "taxable")
                except (ValueError, InvalidOperation) as exc:
                    draft.errors.append(str(exc) if isinstance(exc, ValueError) else f"Row {row_number + 1}: {field_name.title()} is not a number.")
                    amounts[field_name] = Decimal("0")
            taxable_amount = amounts["taxable"]
            if taxable_amount <= 0:
                draft.errors.append(f"Row {row_number + 1}: Taxable value must be positive.")
            taxes = {name: amounts[name] for name in ("igst", "cgst", "sgst")}
            reported_total = cell(row, columns["invoice_total"])
            total_from_sheet: Decimal | None = None
            if reported_total not in (None, ""):
                try:
                    total_from_sheet = _template_amount(reported_total, row_number + 1, "Invoice total", round_extra=True)
                    if not defer_invoice_total_check:
                        combined_tax = sum(taxes.values(), Decimal("0"))
                        expected_tax = total_from_sheet - taxable_amount
                        adjustment = expected_tax - combined_tax
                        if abs(adjustment) <= Decimal("0.02") and adjustment:
                            first_tax = next((name for name in ("igst", "cgst", "sgst") if taxes[name]), None)
                            if first_tax is not None:
                                taxes[first_tax] += adjustment
                        elif total_from_sheet != taxable_amount + combined_tax:
                            draft.errors.append(
                                f"Row {row_number + 1}: invoice total {total_from_sheet} does not match taxable value and tax {taxable_amount + combined_tax}."
                            )
                except ValueError as exc:
                    draft.errors.append(str(exc))
                    total_from_sheet = None
            draft.invoice_total = total_from_sheet
            total = taxable_amount + sum(taxes.values(), Decimal("0"))

            is_purchase = voucher_type == "Purchase"
            stock_item = text(cell(row, columns["item"]))
            if stock_item:
                try:
                    quantity = _template_amount(cell(row, columns["quantity"]), row_number + 1, "Quantity", places=4)
                    if quantity <= 0:
                        raise ValueError(f"Row {row_number + 1}: Quantity must be positive for stock item '{stock_item}'.")
                    unit = unit_hint
                    if not unit:
                        raise ValueError(f"Row {row_number + 1}: Unit is missing for stock item '{stock_item}'. Add a unit to the workbook or select one when creating the voucher manually.")
                    rate = (taxable_amount / quantity).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)
                    draft.inventory.append(InventoryLine(
                        stock_item=stock_item,
                        quantity=quantity,
                        unit=unit,
                        rate=rate,
                        amount=taxable_amount,
                        direction="in" if is_purchase else "out",
                        hsn_code=text(cell(row, columns["hsn"])),
                        product_code=text(cell(row, columns["product_code"])),
                        accounting_ledger_candidates=_MAIN_LEDGER_CANDIDATES[voucher_type],
                    ))
                except ValueError as exc:
                    draft.errors.append(str(exc))
                except InvalidOperation:
                    draft.errors.append(f"Row {row_number + 1}: Quantity is not a number.")

            for amount, candidates, debit in (
                (taxable_amount, _MAIN_LEDGER_CANDIDATES[voucher_type], is_purchase),
                (taxes["igst"], _tax_candidates(voucher_type, "igst"), is_purchase),
                (taxes["cgst"], _tax_candidates(voucher_type, "cgst"), is_purchase),
                (taxes["sgst"], _tax_candidates(voucher_type, "sgst"), is_purchase),
            ):
                if amount:
                    draft.lines.append(Line(
                        candidates[0], amount, debit, ledger_candidates=candidates,
                        is_inventory_accounting=bool(stock_item) and candidates == _MAIN_LEDGER_CANDIDATES[voucher_type],
                    ))
            if party and total:
                draft.lines.append(Line(party, total, not is_purchase, is_party=True))
            elif voucher_type == "Sales" and not party:
                # The input form has B2C rows without a named customer; the caller must choose the party ledger.
                pass
            if continuation and last_draft:
                last_draft.lines.extend(draft.lines)
                last_draft.inventory.extend(draft.inventory)
                combined_lines: dict[tuple[str, bool, bool], Line] = {}
                for line in last_draft.lines:
                    key = (line.ledger.casefold(), line.is_debit, line.is_party)
                    existing = combined_lines.get(key)
                    if existing:
                        existing.amount += line.amount
                    else:
                        combined_lines[key] = line
                last_draft.lines = list(combined_lines.values())
                last_draft.errors.extend(draft.errors)
                if last_draft.invoice_total is None:
                    last_draft.invoice_total = draft.invoice_total
            else:
                out.vouchers.append(draft)
                last_draft = draft
            if len(out.vouchers) > MAX_VOUCHERS:
                raise DocumentError(422, f"The sheet has more than {MAX_VOUCHERS} vouchers; split the file.")

        section_vouchers = out.vouchers[section_output_start:]
        if defer_invoice_total_check:
            for draft in section_vouchers:
                if draft.invoice_total is None:
                    continue
                computed_total = sum((line.amount for line in draft.lines if not line.is_party), Decimal("0"))
                difference = draft.invoice_total - computed_total
                if abs(difference) <= Decimal("1.00"):
                    if difference:
                        party_line = next((line for line in draft.lines if line.is_party), None)
                        if party_line:
                            party_line.amount += difference
                        is_purchase = draft.voucher_type == "Purchase"
                        rounding_candidates = ("Round Off", "Rounding Off", "Rounded Off")
                        draft.lines.insert(
                            max(0, len(draft.lines) - 1),
                            Line(rounding_candidates[0], abs(difference),
                                     is_purchase if difference > 0 else not is_purchase,
                                 ledger_candidates=rounding_candidates),
                        )
                else:
                    draft.errors.append(
                        f"Invoice total {draft.invoice_total} does not match taxable value and reported tax {computed_total}."
                    )
        for draft in section_vouchers:
            validate(draft)

    out.warnings.append("Contiguous rows with the same invoice number and date, plus blank invoice continuation rows, are grouped into one voucher. Rows with different invoice numbers remain separate.")
    if any(draft.inventory for draft in out.vouchers):
        out.warnings.append("Product descriptions were detected and imported as inventory lines; item rates are calculated from taxable value divided by quantity.")
    else:
        out.warnings.append("Tax invoice form detected. Stock-item descriptions are not present in the sheet, so these are imported as accounting vouchers without inventory lines.")
    if any(v.voucher_type == "Sales" for v in out.vouchers) and not (sales_party_ledger or "").strip():
        out.warnings.append("B2C sales rows do not name a customer; select the appropriate Tally party ledger before posting.")
    return out


def _gst_return_columns(header: list[Any]) -> dict[str, Any]:
    columns: dict[str, Any] = {}
    gstin_candidates: list[tuple[int, int]] = []
    rate_taxable: list[int] = []
    rate_igst: list[int] = []
    rate_cgst: list[int] = []
    rate_sgst: list[int] = []
    igst_candidates: list[tuple[int, int]] = []
    cgst_candidates: list[tuple[int, int]] = []
    sgst_candidates: list[tuple[int, int]] = []
    cess_candidates: list[tuple[int, int]] = []

    for index, value in enumerate(header):
        key = _header_key(value)
        if not key:
            continue
        tokens = key.split()
        is_rate_column = "rate" in tokens or key.endswith("tax rate")
        if ("gstin" in key or "gstn" in key or key in {"gst no", "gstno"}) and not any(
            word in key for word in ("my gstin", "company gstin", "ecommerce", "e commerce", "operator")
        ):
            priority = 0 if any(w in key for w in ("supplier", "recipient", "customer", "party", "counterparty")) else 1
            gstin_candidates.append((priority, index))
        if key in {
            "supplier name", "supplier trade name", "trade name of supplier", "supplier legal name",
            "name of supplier", "trade legal name", "dealers name", "dealer s name", "dealer name",
            "trade legal name of supplier", "receiver name", "recipients name", "recipient name",
            "customer name", "customer", "name of customer", "name of the party", "particulars",
            "name address of dealer",
        } or ("supplier" in key and ("name" in key or "trade name" in key)):
            columns.setdefault("party", index)
        elif key in {"party", "party name", "trade name", "counterparty name", "supplier", "name"}:
            columns.setdefault("party", index)
        if (
            "invoice no" in key
            or "inovice no" in key
            or "invoice number" in key
            or key in {"inv no", "bill no", "billno", "bill number", "doc no", "document number", "vch no", "voucher no", "invoice"}
        ) and not any(word in key for word in ("original", "revised", "amended", "shipping", "value", "date")):
            columns.setdefault("number", index)
        if (
            "invoice date" in key
            or "date of invoice" in key
            or key in {"invoice dt", "inovice dt", "document date", "inv date", "vou date", "bill date", "billdt", "doc date", "vch date", "date"}
        ) and not any(word in key for word in ("original", "revised", "amended", "irn", "filing", "receiving", "recd", "shipping")):
            columns.setdefault("date", index)
        has_bucket_pct = bool(re.search(r"\b\d+(?:\.\d+)?\b", key)) and not key.startswith("amount in rs")
        if not has_bucket_pct and (
            ("taxable" in key and ("value" in key or "amount" in key or "amt" in key))
            or key in {"tax val", "taxable val", "taxable"}
        ):
            columns.setdefault("taxable", index)
        elif key in {"exempted", "tax free", "sale sgst taxfree"} or (
            has_bucket_pct
            and "sgst txbl" not in key
            and (
                "txbl" in key
                or key.startswith(("taxable ", "l pur ", "l sales ", "igst pur ", "igst value ", "sale sgst ", "sale igst ", "sales "))
                or (key.startswith("gst ") and "amt" in key)
            )
        ):
            rate_taxable.append(index)

        if (
            "invoice value" in key
            or key in {
                "total invoice value", "invoice amount", "invoice val", "inv amount", "inv value",
                "total document value", "doc value", "bill amt", "bill amount", "total price", "gross total",
            }
            or ("total value" in key and "taxable" not in key)
        ):
            columns.setdefault("invoice_total", index)
        if key in {"document type", "doc type"}:
            columns.setdefault("document_type", index)
        if "reverse charge" in key or key in {"rcm", "supply attract reverse charge"}:
            columns.setdefault("reverse_charge", index)
        if key in {"pos", "place of supply", "state place of supply"} or key.startswith("place of supply "):
            columns.setdefault("place", index)

        if is_rate_column or "eligibility" in key or "txbl" in key or key.startswith("total ") or any(
            w in key for w in ("pur", "value", "sale")
        ):
            continue
        itc_prio = 2 if "availed itc" in key else 0
        if has_bucket_pct:
            if "igst" in key or "integrated tax" in key:
                rate_igst.append(index)
            elif ("cgst" in key or "central tax" in key or "cental tax" in key) and "sgst" not in key:
                rate_cgst.append(index)
            elif ("sgst" in key or "state ut tax" in key or "state tax" in key) and "cgst" not in key:
                rate_sgst.append(index)
        else:
            if "igst" in key or "integrated tax" in key:
                igst_candidates.append((itc_prio, index))
            if ("cgst" in key or "central tax" in key or "cental tax" in key) and "sgst" not in key:
                cgst_candidates.append((itc_prio, index))
            if ("sgst" in key or "state ut tax" in key or "state tax" in key) and "cgst" not in key:
                sgst_candidates.append((itc_prio, index))
            if (("cgst" in key and "sgst" in key) or "cgst sgst" in key):
                columns.setdefault("cgst_sgst", index)
            if "cess" in key:
                cess_candidates.append((itc_prio, index))

    if gstin_candidates:
        columns["gstin"] = min(gstin_candidates)[1]
    if igst_candidates:
        columns["igst"] = min(igst_candidates)[1]
    if cgst_candidates:
        columns["cgst"] = min(cgst_candidates)[1]
    if sgst_candidates:
        columns["sgst"] = min(sgst_candidates)[1]
    if cess_candidates:
        columns["cess"] = min(cess_candidates)[1]
    if rate_taxable and "taxable" not in columns:
        columns["rate_taxable"] = rate_taxable
    if rate_igst and "igst" not in columns:
        columns["rate_igst"] = rate_igst
    if rate_cgst and "cgst" not in columns:
        columns["rate_cgst"] = rate_cgst
    if rate_sgst and "sgst" not in columns:
        columns["rate_sgst"] = rate_sgst
    return columns


def _gst_table_header(rows: list[list[Any]], start: int) -> tuple[int, dict[str, Any]] | None:
    def has_required_fields(cols: dict[str, Any]) -> bool:
        has_taxable = "taxable" in cols or bool(cols.get("rate_taxable"))
        has_tax = any(cols.get(k) is not None for k in ("igst", "cgst", "sgst", "cgst_sgst", "cess", "rate_igst", "rate_cgst", "rate_sgst"))
        return {"gstin", "number", "date"} <= cols.keys() and has_taxable and has_tax

    columns = _gst_return_columns(rows[start])
    if has_required_fields(columns):
        return start + 1, columns
    if start + 1 >= len(rows):
        return None
    if has_required_fields(_gst_return_columns(rows[start + 1])):
        return None

    first, second = rows[start], rows[start + 1]
    width = max(len(first), len(second))
    combined = []
    last_parent = ""
    _PARENT_GROUPS = {"invoice", "invoice details", "tax", "tax amount", "tax details", "original", "original details", "amount in rs"}
    for index in range(width):
        raw_parent = str(first[index] or "").strip() if index < len(first) else ""
        child = str(second[index] or "").strip() if index < len(second) else ""
        if raw_parent:
            last_parent = raw_parent
            parent = raw_parent if len(raw_parent.split()) <= 5 else ""
        elif child and _header_key(last_parent) in _PARENT_GROUPS:
            parent = last_parent
        else:
            parent = ""
        combined.append(f"{parent} {child}".strip())
    columns = _gst_return_columns(combined)
    if has_required_fields(columns):
        return start + 2, columns
    return None


def _gst_sales_csv_columns(header: list[Any]) -> dict[str, int]:
    columns = _gst_return_columns(header)
    keys = [_header_key(value) for value in header]

    party_names = {
        "buyer name", "customer name", "name of customer", "recipient name", "receiver name",
        "trade name of recipient", "outlet name",
    }
    for index, key in enumerate(keys):
        if key in party_names:
            columns["party"] = index
            break
    if "party" not in columns:
        return {}

    gstin_candidates = [
        (0 if any(word in key for word in ("recipient", "receiver", "customer", "buyer")) else 1, index)
        for index, key in enumerate(keys)
        if "gstin" in key or "gstn" in key
    ]
    if gstin_candidates:
        columns["gstin"] = min(gstin_candidates)[1]

    taxable_candidates = [
        (0 if key in {"taxable", "tax val", "taxable val"} else 1 if "taxable" in key else 2, index)
        for index, key in enumerate(keys)
        if key in {"taxable", "tax val", "taxable val", "base value"}
        or ("taxable" in key and ("value" in key or "amount" in key))
    ]
    if taxable_candidates:
        columns["taxable"] = min(taxable_candidates)[1]

    for tax, aliases in {
        "igst": ("igst", "integrated tax"),
        "cgst": ("cgst", "central tax"),
        "sgst": ("sgst", "state ut tax", "state tax"),
        "cess": ("cess",),
    }.items():
        candidates = [
            (0 if "amount" in key else 1 if key in aliases else 2, index)
            for index, key in enumerate(keys)
            if any(alias in key for alias in aliases) and "rate" not in key.split()
        ]
        if candidates:
            columns[tax] = min(candidates)[1]
    return columns


def _parse_gst_sales_csv(data: bytes, filename: str) -> Parsed | None:
    if not filename.lower().endswith(".csv"):
        return None
    rows = _read_rows(data, filename)
    if len(rows) > MAX_ROWS:
        raise DocumentError(422, f"The sheet has {len(rows)} rows; at most {MAX_ROWS} can be imported at once.")

    filename_key = _header_key(filename)
    workbook_text = " ".join(
        [filename, *(str(value or "") for row in rows[:30] for value in row[:40])]
    ).casefold()
    normalized_text = _header_key(workbook_text)
    is_gst_export = bool(
        re.search(r"\br1\b", filename_key)
        or "gstr 1" in normalized_text
        or "gstr format" in normalized_text
        or "gstin uin" in normalized_text
    )
    if not is_gst_export:
        return None

    header_at = None
    columns: dict[str, int] = {}
    for index, row in enumerate(rows[:30]):
        candidate = _gst_sales_csv_columns(row)
        if {"party", "gstin", "number", "date", "taxable"} <= candidate.keys() and {
            "igst", "cgst", "sgst", "cess"
        }.intersection(candidate):
            header_at, columns = index, candidate
            break
    if header_at is None:
        return Parsed(vouchers=[], warnings=[
            "No supported GSTR-1 B2B invoice header was found; include customer, GSTIN, invoice number/date, taxable value, and tax columns."
        ])

    def value(row: list[Any], field: str) -> Any:
        index = columns.get(field)
        return row[index] if index is not None and index < len(row) else None

    records: dict[tuple[str, str, date | None] | tuple[str, int], dict[str, Any]] = {}
    for row_number, row in enumerate(rows[header_at + 1:], start=header_at + 2):
        if not any(str(cell or "").strip() for cell in row):
            continue
        first_value = next((cell for cell in row if str(cell or "").strip()), None)
        if _header_key(first_value) in {"total", "grand total", "subtotal", "sub total"}:
            continue
        number = str(value(row, "number") or "").strip()
        when = _cell_date(value(row, "date"))
        party = str(value(row, "party") or "").strip()
        gstin = str(value(row, "gstin") or "").strip()
        taxable_value = value(row, "taxable")
        raw_taxes = {name: value(row, name) for name in ("igst", "cgst", "sgst", "cess")}
        if not any(item not in (None, "") for item in (taxable_value, *raw_taxes.values())):
            continue
        if not number and when is None and not party and not gstin:
            continue

        identity: tuple[str, str, date | None] | tuple[str, int]
        identity = (gstin.casefold(), number.casefold(), when) if number or when else ("row", row_number)
        record = records.setdefault(identity, {
            "number": number,
            "date": when,
            "party": party,
            "gstin": gstin,
            "place": str(value(row, "place") or "").strip(),
            "taxable": Decimal("0"),
            "taxes": {name: Decimal("0") for name in ("igst", "cgst", "sgst", "cess")},
            "invoice_total": None,
            "errors": [],
            "row": row_number,
        })
        if not record["party"] and party:
            record["party"] = party
        if not record["gstin"] and gstin:
            record["gstin"] = gstin
        if not record["place"] and value(row, "place"):
            record["place"] = str(value(row, "place")).strip()

        try:
            record["taxable"] += _template_amount(taxable_value, row_number, "Taxable value")
        except ValueError as exc:
            record["errors"].append(str(exc))
        for tax, raw_amount in raw_taxes.items():
            try:
                record["taxes"][tax] += _template_amount(raw_amount, row_number, tax.upper(), round_extra=True)
            except ValueError as exc:
                record["errors"].append(str(exc))

        invoice_total = value(row, "invoice_total")
        if record["invoice_total"] is None and invoice_total not in (None, ""):
            try:
                record["invoice_total"] = _template_amount(invoice_total, row_number, "Invoice value", round_extra=True)
            except ValueError as exc:
                record["errors"].append(str(exc))

    output = Parsed(vouchers=[])
    for record in records.values():
        index = len(output.vouchers) + 1
        draft = Draft(
            index=index,
            voucher_type="Sales",
            date=record["date"],
            reference=record["number"] or f"GSTR1-{index}",
            narration=f"Sales invoice {record['number']}".strip(),
            party=record["party"],
            gstin=record["gstin"],
            place_of_supply=record["place"],
            invoice_total=record["invoice_total"],
            errors=list(record["errors"]),
        )
        if not record["number"]:
            draft.errors.append(f"Row {record['row']}: invoice number is missing.")
        if record["date"] is None:
            draft.errors.append(f"Row {record['row']}: invoice date is missing or not understood.")
        if not record["party"]:
            draft.errors.append(f"Row {record['row']}: customer name is missing.")
        if not record["gstin"]:
            draft.errors.append(f"Row {record['row']}: customer GSTIN is missing.")
        if record["taxable"] <= 0:
            draft.errors.append(f"Row {record['row']}: Taxable value must be positive.")

        amounts = {"taxable": record["taxable"], **record["taxes"]}
        for tax, amount in amounts.items():
            if amount:
                candidates = _MAIN_LEDGER_CANDIDATES["Sales"] if tax == "taxable" else _tax_candidates("Sales", tax)
                draft.lines.append(Line(candidates[0], amount, False, ledger_candidates=candidates))
        computed_total = sum((line.amount for line in draft.lines), Decimal("0"))
        party_total = record["invoice_total"] or computed_total
        if record["invoice_total"] is not None:
            difference = record["invoice_total"] - computed_total
            if abs(difference) <= Decimal("1.00"):
                if difference:
                    rounding_candidates = ("Round Off", "Rounding Off", "Rounded Off")
                    draft.lines.append(Line(rounding_candidates[0], abs(difference), difference < 0,
                                            ledger_candidates=rounding_candidates))
            else:
                draft.errors.append(
                    f"Invoice value {record['invoice_total']} does not match taxable value and reported tax {computed_total}; review the source CSV."
                )
        if party_total > 0 and draft.party:
            draft.lines.append(Line(draft.party, party_total, True, is_party=True))
        validate(draft)
        output.vouchers.append(draft)
        if len(output.vouchers) > MAX_VOUCHERS:
            raise DocumentError(422, f"The CSV has more than {MAX_VOUCHERS} invoices; split the file.")

    if output.vouchers:
        output.warnings.append(
            "GSTR-1 B2B rows were imported as Sales vouchers. Review customer and output-tax ledgers before posting."
        )
        output.warnings.append(
            "Credit/debit notes, amendments, B2C rows, and GST summary rows are not imported by this workflow; review those separately."
        )
    else:
        output.warnings.append("No invoice rows were found in the supported GSTR-1 B2B CSV.")
    return output


_GST_IGNORED_SHEETS = ("amend", "b2ba", "note", "credit debit", "summary", "ratewise", "b2c", "tds", "isd", "eco")
_GST_IGNORED_SECTION_TITLES = (
    "amendment", "credit note", "debit note", "debit credit note", "credit debit note",
    "documents reported by eco", "isd credit", "import of goods", "itc reversed", "itc reversal", "itc rejected",
)


def _gst_section_ignored(rows: list[list[Any]], header_at: int) -> str | None:
    title_rows: list[list[Any]] = []
    for row in reversed(rows[max(0, header_at - 4):header_at]):
        first_cell = _header_key(row[0] if row else "")
        if first_cell.startswith("goods and services tax"):
            break
        if any(str(c or "").strip() for c in row[:10]):
            title_rows.append(row)
    context = " ".join(
        _header_key(cell)
        for row in title_rows
        for cell in row[:4]
        if str(cell or "").strip()
    )
    for term in _GST_IGNORED_SECTION_TITLES:
        if term in context:
            if term == "amendment" and ("inward supplies received from registered persons" in context or "taxable inward supplies" in context):
                continue
            return " ".join(
                str(cell).strip()
                for row in reversed(title_rows)
                for cell in row[:3]
                if str(cell or "").strip()
            ) or term
    return None


def _parse_gst_return_workbook(
    data: bytes, filename: str, default_type: str | None = None
) -> Parsed | None:
    lower_name = filename.lower()
    if lower_name.endswith(".csv"):
        sheets = [("CSV", _read_rows(data, filename))]
    elif lower_name.endswith((".xlsx", ".xls")):
        sheets = _read_excel_sheets(data, filename)
    else:
        return None
    if sheets:
        first_sheet_text = " ".join(
            str(value or "").casefold()
            for row in sheets[0][1][:10]
            for value in row[:20]
        )
        if "please do not make any changes to the headers" in first_sheet_text or "stock item description" in first_sheet_text:
            return None

    gst_markers = (
        "gstr", "return period", "tax period", "gstin :", "gstin of supplier",
        "gstin of recipient", "b2b sez de", "integrated tax", "central tax", "state ut tax",
    )
    workbook_text = " ".join(
        [filename, *(name for name, _ in sheets)]
        + [
            str(value or "")
            for _, rows in sheets
            for row in rows[:20]
            for value in row[:30]
        ]
    ).casefold()
    normalized_workbook_text = _header_key(workbook_text)
    if (
        not any(marker in normalized_workbook_text for marker in gst_markers if marker != "gstin :")
        and not re.search(r"\b(?:2[ab]|r1|gstr1|gstr2a|gstr2b)\b", normalized_workbook_text)
        and not re.search(r"\bgstin\s*:", workbook_text)
        and not (
            any(tok in normalized_workbook_text for tok in ("gstin", "gst no", "gstno"))
            and any(tax in normalized_workbook_text for tax in ("igst", "cgst", "sgst"))
        )
    ):
        return None
    total_rows = sum(1 for _, rows in sheets for r in rows if any(str(c or "").strip() for c in r))
    if total_rows > MAX_ROWS:
        raise DocumentError(422, f"The workbook has {total_rows} rows across its sheets; at most {MAX_ROWS} can be imported at once.")

    tables: list[tuple[str, list[list[Any]], int, int, dict[str, Any]]] = []
    ignored_sheets: set[str] = set()
    for sheet_name, rows in sheets:
        normalized_sheet = _header_key(sheet_name)
        excluded = (
            any(
                term in normalized_sheet
                and not (term == "b2ba" and re.search(r"\bb2b\b", normalized_sheet))
                for term in _GST_IGNORED_SHEETS
            )
            or normalized_sheet.startswith("cdn")
        )
        if excluded:
            if any(_gst_return_columns(row).get("number") is not None for row in rows[:100]):
                ignored_sheets.add(sheet_name)
            continue
        header_at = 0
        while header_at < len(rows):
            header = _gst_table_header(rows, header_at)
            if header:
                data_at, columns = header
                ignored_title = _gst_section_ignored(rows, header_at)
                if ignored_title:
                    ignored_sheets.add(ignored_title)
                else:
                    tables.append((sheet_name, rows, header_at, data_at, columns))
                header_at = data_at
                continue
            header_at += 1

    if not tables:
        if any(
            len(rows[0]) >= 2
            and _header_key(rows[0][0]) == "particulars"
            and _header_key(rows[0][1]) in {"no of vouchers", "number of vouchers"}
            for _, rows in sheets if rows
        ):
            return Parsed(vouchers=[], warnings=[
                "This GSTR-1 file contains period summary totals, not invoice-level details. Export the B2B invoice details and import that file to create Tally vouchers."
            ])
        return Parsed(vouchers=[], warnings=[
            "No supported GST B2B invoice table was found; check that the workbook contains invoice-level B2B rows."
        ])
    skipped_itemwise = any("itemwise" in _header_key(name) or "line item" in _header_key(name) for name, *_ in tables)
    if skipped_itemwise:
        tables = [
            table for table in tables
            if "itemwise" not in _header_key(table[0]) and "line item" not in _header_key(table[0])
        ] or tables

    if default_type in {"Sales", "Purchase"}:
        voucher_type = default_type
    else:
        fname_key = _header_key(filename)
        if re.search(r"\b(?:r1|gstr1|gstr 1)\b", fname_key):
            voucher_type = "Sales"
        elif re.search(r"\b(?:2[ab]|4a|gstr2a|gstr2b|gstr4a)\b", fname_key):
            voucher_type = "Purchase"
        else:
            has_sales_markers = bool(
                re.search(r"\b(?:r1|gstr1|gstr 1)\b", normalized_workbook_text)
                or any(
                    term in normalized_workbook_text
                    for term in (
                        "gstr1", "b2b sez de", "receiver name", "recipients name", "customer name",
                        "sales register", "l sales", "sale sgst", "sale igst", "outward",
                    )
                )
            )
            has_purchase_markers = bool(
                re.search(r"\b(?:2[ab]|4a|gstr2a|gstr2b|gstr4a)\b", normalized_workbook_text)
                or any(term in normalized_workbook_text for term in ("supplier", "inward", "l pur", "purchase book"))
            )
            voucher_type = "Sales" if has_sales_markers and not has_purchase_markers else "Purchase"
    is_sales = voucher_type == "Sales"

    output = Parsed(vouchers=[])
    seen_invoices: set[tuple[str, str, date | None]] = set()
    skipped_duplicates = False

    missing_invoice_values = False
    missing_party_names = False
    has_reverse_charge = False
    for sheet_name, rows, header_at, data_at, columns in tables:
        next_header = next(
            (
                index for index in range(data_at, len(rows))
                if _gst_table_header(rows, index) is not None
                or (
                    index > data_at + 1
                    and sum(1 for c in rows[index] if str(c or "").strip()) <= 2
                    and _gst_section_ignored(rows, index + 1) is not None
                )
            ),
            len(rows),
        )
        records: dict[tuple[str, str, date | None] | tuple[str, int], dict[str, Any]] = {}
        last_identity: tuple[str, str, date | None] | None = None

        def value(row: list[Any], field: str) -> Any:
            index = columns.get(field)
            return row[index] if isinstance(index, int) and index < len(row) else None

        def bucket_values(row: list[Any], field: str) -> list[Any]:
            indexes = columns.get(field)
            if not isinstance(indexes, list):
                return []
            return [row[idx] if idx < len(row) else None for idx in indexes]

        for row_number, row in enumerate(rows[data_at:next_header], start=data_at + 1):
            if not any(str(cell or "").strip() not in {"", "-", "–", "—"} for cell in row):
                last_identity = None
                continue
            first_value = next((cell for cell in row if str(cell or "").strip()), None)
            if _header_key(first_value) in {"total", "grand total", "subtotal", "sub total"}:
                last_identity = None
                continue

            number = str(value(row, "number") or "").strip()
            document_type = str(value(row, "document_type") or "").strip().casefold()
            if "cdn" in _header_key(sheet_name) and not document_type:
                ignored_sheets.add(sheet_name)
                continue
            if document_type and any(term in document_type for term in ("credit", "debit", "note", "amend")):
                ignored_sheets.add(sheet_name)
                continue
            if "cdn" in _header_key(sheet_name) and document_type and "invoice" not in document_type:
                ignored_sheets.add(sheet_name)
                continue
            when = _cell_date(value(row, "date"))
            party = str(value(row, "party") or "").strip()
            gstin = str(value(row, "gstin") or "").strip()
            reverse_charge = str(value(row, "reverse_charge") or "").strip().casefold() in {"y", "yes", "true", "1"}
            raw_taxable = value(row, "taxable")
            rate_taxable_vals = bucket_values(row, "rate_taxable")
            raw_tax_values = {name: value(row, name) for name in ("igst", "cgst", "sgst", "cess")}
            rate_tax_vals = {
                "igst": bucket_values(row, "rate_igst"),
                "cgst": bucket_values(row, "rate_cgst"),
                "sgst": bucket_values(row, "rate_sgst"),
            }
            raw_combined_tax = value(row, "cgst_sgst")
            raw_total = value(row, "invoice_total")
            all_amount_cells = [
                raw_taxable,
                *rate_taxable_vals,
                *raw_tax_values.values(),
                *(v for lst in rate_tax_vals.values() for v in lst),
                raw_combined_tax,
            ]
            has_amount = any(item not in (None, "") for item in all_amount_cells)
            if (not number and when is None and not party and not gstin) and raw_total not in (None, ""):
                last_identity = None
                continue
            if (not number or when is None) and last_identity is not None and has_amount:
                previous = records.get(last_identity)
                if previous is not None and (
                    not number or number.casefold() == previous["number"].casefold()
                ) and (
                    when is None or when == previous["date"]
                ) and (
                    not party or party.casefold() == previous["party"].casefold()
                ) and (
                    not gstin or gstin.casefold() == previous["gstin"].casefold()
                ):
                    number = number or previous["number"]
                    when = when or previous["date"]
                    party = party or previous["party"]
                    gstin = gstin or previous["gstin"]
            if not has_amount or (not number and not when and not party and not gstin):
                continue

            identity: tuple[str, str, date | None] | tuple[str, int]
            if number or when:
                identity = (gstin.casefold(), number.casefold(), when)
            else:
                identity = ("row", row_number)
            if isinstance(identity, tuple) and len(identity) == 3:
                last_identity = identity
            record = records.get(identity)
            if record is None:
                record = {
                    "number": number,
                    "date": when,
                    "party": party,
                    "gstin": gstin,
                    "place": str(value(row, "place") or "").strip(),
                    "reverse_charge": reverse_charge,
                    "taxable": Decimal("0"),
                    "taxes": {name: Decimal("0") for name in ("igst", "cgst", "sgst", "cess")},
                    "invoice_total": None,
                    "errors": [],
                    "row": row_number,
                    "has_party_col": "party" in columns,
                }
                records[identity] = record
            else:
                record["reverse_charge"] = record["reverse_charge"] or reverse_charge
                if not record["party"] and party:
                    record["party"] = party
                if not record["place"] and value(row, "place"):
                    record["place"] = str(value(row, "place")).strip()

            if "taxable" in columns:
                try:
                    taxable = _template_amount(raw_taxable, row_number, "Taxable value")
                except (ValueError, InvalidOperation) as exc:
                    record["errors"].append(str(exc) if isinstance(exc, ValueError) else f"Row {row_number}: taxable value is not a number.")
                    taxable = Decimal("0")
                record["taxable"] += taxable
            else:
                for raw_bucket in rate_taxable_vals:
                    try:
                        record["taxable"] += _template_amount(raw_bucket, row_number, "Taxable value", round_extra=True)
                    except (ValueError, InvalidOperation) as exc:
                        record["errors"].append(str(exc) if isinstance(exc, ValueError) else f"Row {row_number}: taxable value is not a number.")

            for name in ("igst", "cgst", "sgst", "cess"):
                if name in columns or name not in rate_tax_vals:
                    try:
                        amount = _template_amount(raw_tax_values[name], row_number, name.upper(), round_extra=True)
                    except (ValueError, InvalidOperation) as exc:
                        record["errors"].append(str(exc) if isinstance(exc, ValueError) else f"Row {row_number}: {name.upper()} is not a number.")
                        amount = Decimal("0")
                    record["taxes"][name] += amount
                else:
                    for raw_tax_bucket in rate_tax_vals[name]:
                        try:
                            record["taxes"][name] += _template_amount(raw_tax_bucket, row_number, name.upper(), round_extra=True)
                        except (ValueError, InvalidOperation) as exc:
                            record["errors"].append(str(exc) if isinstance(exc, ValueError) else f"Row {row_number}: {name.upper()} is not a number.")

            if raw_combined_tax not in (None, "") and "cgst" not in columns and "sgst" not in columns:
                try:
                    combined = _template_amount(raw_combined_tax, row_number, "CGST + SGST", round_extra=True)
                    if combined % Decimal("0.02"):
                        record["errors"].append(
                            f"Row {row_number}: combined CGST and SGST cannot be split evenly to paise; check the GST report."
                        )
                    else:
                        record["taxes"]["cgst"] += combined / 2
                        record["taxes"]["sgst"] += combined / 2
                except (ValueError, InvalidOperation) as exc:
                    record["errors"].append(str(exc) if isinstance(exc, ValueError) else f"Row {row_number}: combined CGST and SGST is not a number.")

            raw_total = value(row, "invoice_total")
            if record["invoice_total"] is None and raw_total not in (None, ""):
                try:
                    record["invoice_total"] = _template_amount(raw_total, row_number, "Invoice value", round_extra=True)
                except (ValueError, InvalidOperation) as exc:
                    record["errors"].append(str(exc) if isinstance(exc, ValueError) else f"Row {row_number}: invoice value is not a number.")

        for identity, record in records.items():
            if identity in seen_invoices:
                skipped_duplicates = True
                continue
            if len(identity) == 3:
                seen_invoices.add(identity)
            voucher_index = len(output.vouchers) + 1
            party_value = record["party"]
            if not party_value and not record["has_party_col"] and record["gstin"]:
                party_value = record["gstin"]
                missing_party_names = True
            draft = Draft(
                index=voucher_index,
                voucher_type=voucher_type,
                date=record["date"],
                reference=record["number"] or f"GST-{voucher_index}",
                narration=f"{voucher_type} invoice {record['number']}".strip(),
                party=party_value,
                supplier_reference=None if is_sales else (record["number"] or None),
                gstin=record["gstin"],
                place_of_supply=record["place"],
                invoice_total=record["invoice_total"],
                errors=list(record["errors"]),
            )
            party_role = "customer" if is_sales else "supplier"
            if not record["number"]:
                draft.errors.append(f"Row {record['row']}: invoice number is missing.")
            if record["date"] is None:
                draft.errors.append(f"Row {record['row']}: invoice date is missing or not understood.")
            if not party_value:
                draft.errors.append(f"Row {record['row']}: {party_role} name is missing.")
            if not record["gstin"]:
                draft.errors.append(f"Row {record['row']}: {party_role} GSTIN is missing.")
            if record["taxable"] <= 0:
                draft.errors.append(f"Row {record['row']}: Taxable value must be positive.")
            is_rcm = bool(record.get("reverse_charge"))
            if is_rcm and not is_sales:
                has_reverse_charge = True
                candidates = _MAIN_LEDGER_CANDIDATES["Purchase"]
                if record["taxable"]:
                    draft.lines.append(Line(candidates[0], record["taxable"], True, ledger_candidates=candidates))
            else:
                amounts = {"taxable": record["taxable"], **record["taxes"]}
                for name in ("taxable", "igst", "cgst", "sgst", "cess"):
                    amount = amounts[name]
                    if amount:
                        candidates = _MAIN_LEDGER_CANDIDATES[voucher_type] if name == "taxable" else _tax_candidates(voucher_type, name)
                        draft.lines.append(Line(candidates[0], amount, not is_sales, ledger_candidates=candidates))

            computed_total = sum((line.amount for line in draft.lines), Decimal("0"))
            supplier_total = record["invoice_total"]
            missing_invoice_values = missing_invoice_values or supplier_total is None
            party_total = computed_total
            if supplier_total is not None:
                difference = supplier_total - computed_total
                if abs(difference) <= Decimal("1.00"):
                    if difference:
                        rounding_candidates = ("Round Off", "Rounding Off", "Rounded Off")
                        round_is_debit = difference < 0 if is_sales else difference > 0
                        draft.lines.append(Line(rounding_candidates[0], abs(difference), round_is_debit,
                                                ledger_candidates=rounding_candidates))
                    party_total = supplier_total
                else:
                    draft.errors.append(
                        f"Invoice value {supplier_total} does not match taxable value and reported tax {computed_total}; review the source workbook."
                    )
            if party_total > 0 and draft.party:
                draft.lines.append(Line(draft.party, party_total, is_sales, is_party=True))
            validate(draft)
            output.vouchers.append(draft)
            if len(output.vouchers) > MAX_VOUCHERS:
                raise DocumentError(422, f"The workbook has more than {MAX_VOUCHERS} invoices; split the file.")

    if not output.vouchers:
        output.warnings.append("No invoice rows were found in the supported GST B2B invoice sheets.")
        return output
    output.warnings.append(
        f"GST B2B invoice rows were imported as {voucher_type} vouchers. Review {party_role} ledgers, GST ledgers, and invoice totals before posting."
    )
    output.warnings.append(
        "Credit/debit notes, amended invoices, B2C rows, and GST summary sheets are not imported by this workflow; review those separately."
    )
    if skipped_itemwise:
        output.warnings.append("Item-wise tabs were skipped when an invoice-level summary tab was available, to avoid duplicate vouchers.")
    if skipped_duplicates:
        output.warnings.append("Duplicate invoice rows from repeated workbook sheets were skipped.")
    if ignored_sheets:
        output.warnings.append("Non-invoice GST sections were skipped: " + ", ".join(sorted(ignored_sheets)) + ".")
    if missing_invoice_values:
        output.warnings.append("Some invoice rows do not contain a printed invoice value; totals use taxable value plus reported GST.")
    if missing_party_names:
        output.warnings.append("Party names were not present in the GST export, so GSTIN values are shown as provisional party names; select the matching Tally ledgers before posting.")
    if has_reverse_charge:
        output.warnings.append(
            "Reverse-charge (RCM) invoices were imported with supplier payable equal to taxable value; account for RCM GST liability and ITC separately in Tally."
        )
    return output


def parse_sheet(
    data: bytes,
    filename: str,
    default_type: str | None,
    name_hint: str,
    sales_party_ledger: str | None = None,
    column_mapping: dict[str, str] | None = None,
    import_gst_return: bool = False,
) -> Parsed:
    if import_gst_return and column_mapping is None:
        gst_sales_csv = _parse_gst_sales_csv(data, filename)
        if gst_sales_csv is not None:
            return gst_sales_csv
        gst_return = _parse_gst_return_workbook(data, filename, default_type)
        if gst_return is not None:
            return gst_return
    rows = _read_rows(data, filename)
    if len(rows) > MAX_ROWS:
        raise DocumentError(422, f"The sheet has {len(rows)} rows; at most {MAX_ROWS} can be imported at once.")
    if column_mapping is None:
        tax_invoice = _parse_tax_invoice_workbook(rows, name_hint, sales_party_ledger)
        if tax_invoice is not None:
            return tax_invoice
        header_at = next((i for i, row in enumerate(rows[:30]) if _vouchrit_columns(row).get("party") is not None), None)
        if header_at is not None:
            return _parse_vouchrit_template(rows, header_at, filename, name_hint, default_type)
        journal_header = next((i for i, row in enumerate(rows[:30]) if any(_header_key(c) == "reference no invoice no" for c in row)), None)
        if journal_header is not None:
            return _parse_journal_template(rows, journal_header, filename, name_hint)
    header_at = next((i for i, r in enumerate(rows) if any(str(c or "").strip() for c in r)), None)
    if header_at is None:
        raise DocumentError(422, "The sheet is empty.")
    col: dict[str, int] = {}
    if column_mapping is not None:
        normalized_mapping = {_header_key(value): field for field, value in column_mapping.items()}
        header_at = next(
            (
                index for index, row in enumerate(rows[:30])
                if {"date", "ledger", "debit", "credit"} <= {
                    normalized_mapping.get(_header_key(cell), "") for cell in row
                }
            ),
            None,
        )
        if header_at is None:
            raise DocumentError(422, "Could not find the mapped Date, Ledger, Debit, and Credit columns in this file.")
        for index, cell in enumerate(rows[header_at]):
            field_name = normalized_mapping.get(_header_key(cell))
            if field_name and field_name not in col:
                col[field_name] = index
    else:
        for j, cell in enumerate(rows[header_at]):
            key = str(cell or "").strip().lower()
            for field_name, names in _ALIASES.items():
                if key in names and field_name not in col:
                    col[field_name] = j
    missing = [f for f in ("date", "ledger", "debit", "credit") if f not in col]
    if missing:
        raise DocumentError(422, f"Missing column(s): {', '.join(missing)}. Expected a header row with Date, Ledger, Debit, Credit "
                                 "(optional: Voucher Type, Voucher No, Narration).")
    if column_mapping is None and "type" not in col and not default_type:
        raise DocumentError(422, "The sheet has no 'Voucher Type' column; pass voucher_type to apply one type to every voucher.")

    out = Parsed(vouchers=[])
    current: Draft | None = None
    current_key: tuple | None = None

    def get(r: list[Any], name: str) -> Any:
        j = col.get(name)
        return r[j] if j is not None and j < len(r) else None

    def close() -> None:
        nonlocal current, current_key
        if current is not None:
            validate(current)
            out.vouchers.append(current)
        current, current_key = None, None

    for offset, r in enumerate(rows[header_at + 1:], start=header_at + 2):          # offset = 1-based sheet row number
        if not any(str(c or "").strip() for c in r):
            continue
        ledger = str(get(r, "ledger") or "").strip()
        dr, dr_err = _cell_amount(get(r, "debit"))
        cr, cr_err = _cell_amount(get(r, "credit"))
        problems = [f"Row {offset}: debit {dr_err}" if dr_err else "", f"Row {offset}: credit {cr_err}" if cr_err else ""]
        number = str(get(r, "number") or "").strip()
        vtype = str(get(r, "type") or "").strip() or (default_type or "")
        when = _cell_date(get(r, "date"))
        narration = str(get(r, "narration") or "").strip()
        key = (number, when, vtype) if number else None

        # A numbered row belongs to the voucher with the same (number, date, type); a new key starts a new voucher.
        # Un-numbered rows continue the current voucher until it balances, then the next row starts a new one.
        if current is None:
            starts_new = True
        elif key is not None:
            starts_new = key != current_key
        else:
            starts_new = current_key is not None or (bool(current.lines) and current.debit == current.credit)
        if starts_new:
            close()
            idx = len(out.vouchers) + 1
            if idx > MAX_VOUCHERS:
                raise DocumentError(422, f"The sheet has more than {MAX_VOUCHERS} vouchers; split the file.")
            current = Draft(index=idx, voucher_type=vtype, date=when, reference=number or f"XLS-{name_hint}-{idx}", narration=narration)
            current_key = key
        assert current is not None
        if narration and not current.narration:
            current.narration = narration
        for p in problems:
            if p:
                current.errors.append(p)
        if dr_err or cr_err:
            continue
        if dr > 0 and cr > 0:
            current.errors.append(f"Row {offset}: a row cannot have both a debit and a credit.")
        elif dr == 0 and cr == 0:
            current.errors.append(f"Row {offset}: ledger '{ledger}' has no amount.")
        else:
            current.lines.append(Line(ledger=ledger, amount=dr if dr > 0 else cr, is_debit=dr > 0))
    close()
    if not out.vouchers:
        out.warnings.append("No voucher rows were found under the header.")
    return out


_PDF_NUMBER = r"(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d{1,4})?"
_PDF_MONEY = r"(?:\d{1,2}(?:,\d{2})*,\d{3}|\d{1,3}(?:,\d{3})+|\d+)(?:\.\d{1,3})?"
_PDF_CURRENCY = r"(?:Rs\.?|INR|[₹¥`*=?]|\[|\]|\(cid:\d+\))"
_PDF_GSTIN = re.compile(r"\b\d{2}[A-Z]{5}\d{4}[A-Z][A-Z0-9]Z[A-Z0-9]\b", re.I)
_PDF_ITEM = re.compile(
    rf"^\s*(?P<number>\d{{1,4}})\.\s+(?P<description>.+?)\s+"
    rf"(?P<hsn>[A-Z0-9-]{{4,12}})\s+(?P<quantity>{_PDF_NUMBER})\s*"
    rf"(?P<unit>[A-Z][A-Z.]{{0,15}})\s+(?P<list_price>{_PDF_MONEY})\s+"
    rf"(?P<discount>{_PDF_NUMBER})\s*%\s+(?P<price>{_PDF_MONEY})\s+"
    rf"(?:{_PDF_CURRENCY}\s*)*(?P<amount>{_PDF_MONEY})\s*$",
    re.IGNORECASE,
)
_PDF_TALLY_ITEM = re.compile(
    rf"^\s*(?P<number>\d{{1,4}})\s+(?P<description>.+?)\s+"
    rf"(?P<hsn>[A-Z0-9-]{{4,12}})\s+(?P<quantity>{_PDF_NUMBER})\s*"
    rf"(?P<unit>[A-Z][A-Z.]{{0,15}})\s+(?P<price>{_PDF_MONEY})\s+"
    rf"[A-Z][A-Z.]{{0,15}}\s+(?:{_PDF_CURRENCY}\s*)*(?P<amount>{_PDF_MONEY})\s*$",
    re.IGNORECASE,
)
_PDF_TALLY_ITEM_LIST_PRICE = re.compile(
    rf"^\s*(?P<number>\d{{1,4}})\s+(?P<description>.+?)\s+"
    rf"(?P<hsn>[A-Z0-9-]{{4,12}})\s+(?P<quantity>{_PDF_NUMBER})\s*"
    rf"(?P<unit>[A-Z][A-Z.]{{0,15}})\s+(?P<list_price>{_PDF_MONEY})\s+"
    rf"(?P<price>{_PDF_MONEY})\s+[A-Z][A-Z.]{{0,15}}\s+(?:{_PDF_CURRENCY}\s*)*(?P<amount>{_PDF_MONEY})\s*$",
    re.IGNORECASE,
)
_PDF_TALLY_ITEM_LIST_PRICE_OCR = re.compile(
    rf"^\s*(?:(?P<number>\d{{1,4}})\s+)?(?P<description>(?=.*[A-Za-z]).+?)\s+"
    rf"(?P<hsn>\d{{4,12}})\s+(?P<quantity>{_PDF_NUMBER})\s*"
    rf"(?P<unit>[A-Z][A-Z.]{{0,15}})\s+(?P<list_price>{_PDF_MONEY})\s+"
    rf"(?P<price>{_PDF_MONEY})\s+(?:[A-Z][A-Z.]{{0,15}}\s+)?(?:{_PDF_CURRENCY}\s*)*(?P<amount>{_PDF_MONEY})\s*$",
    re.IGNORECASE,
)
_PDF_TALLY_ITEM_NO_HSN = re.compile(
    rf"^\s*(?P<number>\d{{1,4}})\s+(?P<description>.+?)\s+"
    rf"(?P<quantity>{_PDF_NUMBER})\s*(?P<unit>[A-Z][A-Z.]{{0,15}})\s+"
    rf"(?P<price>{_PDF_MONEY})\s+[A-Z][A-Z.]{{0,15}}\s+(?:{_PDF_CURRENCY}\s*)*(?P<amount>{_PDF_MONEY})\s*$",
    re.IGNORECASE,
)
_PDF_BOX_QTY_ITEM = re.compile(
    rf"^\s*(?P<number>\d{{1,4}})\s+(?P<description>.+?)\s+"
    rf"(?P<hsn>\d{{4,12}})\s+\d{{1,6}}(?:\.\d{{1,2}})?\s+"
    rf"(?P<quantity>{_PDF_NUMBER})\s*(?P<unit>[A-Z][A-Z.]{{0,15}})\s+"
    rf"(?P<price>{_PDF_MONEY})\s+(?:{_PDF_CURRENCY}\s*)*(?P<amount>{_PDF_MONEY})\s*$",
    re.IGNORECASE,
)
_PDF_PACK_PCS_ITEM = re.compile(
    rf"^\s*(?P<number>\d{{1,3}})\s+(?P<description>(?=.*[A-Za-z]).+?)\s+"
    rf"(?P<pack>\d{{1,4}}[*xX×]\d{{1,4}})\s+(?P<quantity>{_PDF_NUMBER})\s+"
    rf"(?P<price>{_PDF_MONEY})\s+(?:{_PDF_CURRENCY}\s*)*(?P<amount>{_PDF_MONEY})\s*$",
    re.IGNORECASE,
)
_PDF_PACK_PCS_MTS_ITEM = re.compile(
    rf"^\s*(?P<number>\d{{1,3}})\s+(?P<description>(?=.*[A-Za-z]).+?)\s+"
    rf"(?P<pcs>{_PDF_NUMBER})\s+(?P<mts>{_PDF_NUMBER})\s+"
    rf"(?P<price>{_PDF_MONEY})\s+(?:{_PDF_CURRENCY}\s*)*(?P<amount>{_PDF_MONEY})\s*$",
    re.IGNORECASE,
)
_PDF_LANCER_FOOTWEAR_ITEM = re.compile(
    rf"^\s*(?P<number>\d{{1,3}})\s+(?P<description>(?=.*[A-Za-z]).+?)\s+"
    rf"(?:\d{{1,2}}(?:[Xx*]\d{{1,2}})?\s+[A-Z]{{1,3}}\s+)?"
    rf"(?P<hsn>\d{{6,8}})\s+(?P<ctn>\d+)\s+(?P<quantity>\d+)\s+"
    rf"\d+(?:\.\d{{1,2}})?\s+\d+(?:\.\d{{1,2}})?\s+"
    rf"(?P<price>{_PDF_MONEY})\s+(?P<row_total>{_PDF_MONEY})\s+"
    rf"(?:\d*\.\d{{1,2}})\s+(?P<amount>{_PDF_MONEY})\s+"
    rf"\d+\.\d{{2}}\s+{_PDF_MONEY}\s+\d+\.\d{{2}}\s+{_PDF_MONEY}\s+\d+\.\d{{2}}\s+{_PDF_MONEY}\s*$",
    re.IGNORECASE,
)
_PDF_NET_RATE_TAX_ITEM = re.compile(
    rf"^\s*(?P<number>\d{{1,4}})\s+(?P<description>(?=.*[A-Za-z]).+?)\s+"
    rf"(?P<hsn>\d{{4,12}})\s+(?P<net_rate>{_PDF_MONEY})[)\]]?\s+"
    rf"(?:(?P<tax_rate>\d{{1,2}}(?:\.\d{{1,2}})?)\s*%?\s+)?"
    rf"(?P<quantity>{_PDF_NUMBER})\s*(?P<unit>[A-Z][A-Z.]{{0,15}})\s+"
    rf"(?P<price>{_PDF_MONEY})\s+(?P<taxable>{_PDF_MONEY})\s+"
    rf"(?:{_PDF_CURRENCY}\s*)*(?P<amount>{_PDF_MONEY})\s*$",
    re.IGNORECASE,
)
_PDF_SHIV_FOOTWEAR_ITEM = re.compile(
    rf"^\s*(?P<number>\d{{1,4}})\s+(?P<description>.+?)\s+"
    rf"(?:(?P<hsn>\d{{4,12}})\s+)?"
    rf"(?P<size>\d+\*\d+(?:/\d+\*\d+)?|Primary\s+Batch)\s+"
    rf"(?P<quantity>{_PDF_NUMBER})\s*(?P<unit>[A-Z][A-Z.]{{0,15}})\s+"
    rf"(?P<mrp>{_PDF_MONEY})\s+(?P<list_price>{_PDF_MONEY})\s+"
    rf"(?P<price>{_PDF_MONEY})\s+(?P<rate_unit>[A-Z][A-Z.]{{0,15}})\s+"
    rf"(?:{_PDF_CURRENCY}\s*)*(?P<amount>{_PDF_MONEY})\s*$",
    re.IGNORECASE,
)


def _clean_pdf_line(line: str) -> str:
    cleaned = re.sub(r"\(cid:\d+\)", " ", line).replace("|", " ")
    cleaned = re.sub(r"(\d),\s+(\d{2}(?=,\d{3})|\d{3}\b)", r"\1,\2", cleaned)
    return re.sub(r"(\d+\.\d{2})(?=\d+\.\d{2}\b)", r"\1 ", cleaned)


def _merge_wrapped_invoice_lines(page_text: str) -> list[str]:
    """Yield cleaned lines, joining multi-line wrapped footwear/tax table rows when present."""
    raw_lines = [_clean_pdf_line(line) for line in page_text.splitlines()]
    tax_tail_re = re.compile(
        rf"\b\d+\.\d{{2}}\s+{_PDF_MONEY}\s+\d+\.\d{{2}}\s+{_PDF_MONEY}\s+\d+\.\d{{2}}\s+{_PDF_MONEY}\s*$"
    )
    row_start_re = re.compile(r"^\s*\d{1,3}\s+[A-Za-z]")
    stop_re = re.compile(r"^\s*(?:GRAND\s+TOTAL|Gross\s+Total|Total\b|Invoice\s+Value|Signature\s*:)", re.I)

    out: list[str] = []
    pending: list[str] = []
    in_wrapped_table = any(re.search(r"\bEX-FAC[A-Z]*\b", ln, re.I) for ln in raw_lines) and any(
        re.search(r"\bIGST\s*TAX\b", ln, re.I) for ln in raw_lines
    )

    def flush_pending() -> None:
        if not pending:
            return
        if len(pending) > 1 and tax_tail_re.search(pending[0]):
            base = pending[0].strip()
            rest = " ".join(part.strip() for part in pending[1:] if part.strip())
            if rest and re.search(r"\d+\.(?=\s)", base):
                tail_dec = re.match(r"^(.*?)(?:^|\s)(\d{2})$", rest)
                if tail_dec:
                    base = re.sub(r"(\d+\.)(?=\s)", rf"\g<1>{tail_dec.group(2)}", base, count=1)
                    rest = tail_dec.group(1).strip()
            if rest and re.search(r"(?<![.\d])\d+\s+\.\d{2}\b", base):
                tail_dot_dec = re.match(r"^(.*?)(?:^|\s)(\.\d{2})$", rest)
                if tail_dot_dec:
                    base = re.sub(r"((?<![.\d])\d+)(?=\s+\.\d{2}\b)", rf"\g<1>{tail_dot_dec.group(2)}", base, count=1)
                    rest = tail_dot_dec.group(1).strip()
            if rest:
                split_match = re.search(
                    r"\s+(?:(?:\d{1,2}(?:[Xx*]\d{1,2})?\s+[A-Z]{1,3}\s+)?\d{6,8})\b",
                    base,
                )
                if split_match:
                    head = base[:split_match.start()]
                    sep = "" if head.endswith("/") else " "
                    base = f"{head}{sep}{rest}{base[split_match.start():]}"
                else:
                    base = f"{base} {rest}"
            base = re.sub(r"(\d)\.\s+(\d{2}\b)", r"\1.\2", base)
            base = re.sub(r"(?<![.\d])(\d+)\s+\.(\d{2}\b)", r"\1.\2", base)
            out.append(base)
            pending.clear()
            return

        joined = ""
        for part in pending:
            s = part.strip()
            if not s:
                continue
            if not joined:
                joined = s
            elif joined.endswith("/"):
                joined += s
            elif re.match(r"^\d{2}(?:\s|$)", s) and joined.endswith("."):
                joined += s
            elif re.match(r"^\.\d{2}(?:\s|$)", s) and re.search(r"(?<![.\d])\d+$", joined):
                joined += s
            else:
                joined += " " + s
        if joined:
            joined = re.sub(r"(\d)\.\s+(\d{2}\b)", r"\1.\2", joined)
            joined = re.sub(r"(?<![.\d])(\d+)\s+\.(\d{2}\b)", r"\1.\2", joined)
            out.append(joined)
        pending.clear()

    if not in_wrapped_table:
        return raw_lines

    new_row_re = re.compile(r"^\s*\d{1,3}\s+[A-Za-z].*\b\d{6,8}\b")
    table_active = False
    for line in raw_lines:
        if not table_active:
            out.append(line)
            if re.search(r"\bIGST\s*TAX\b", line, re.I):
                table_active = True
            continue
        if stop_re.match(line):
            flush_pending()
            table_active = False
            out.append(line)
            continue
        if not pending:
            if row_start_re.match(line):
                pending.append(line)
            else:
                out.append(line)
        else:
            pending_complete = any(tax_tail_re.search(part) for part in pending)
            current_num_m = re.match(r"^\s*(\d{1,3})\b", pending[0])
            next_num_m = row_start_re.match(line)
            next_row_num_m = re.match(r"^\s*(\d{1,3})\b", line) if next_num_m else None
            starts_next_numbered_row = bool(
                next_row_num_m
                and (not current_num_m or next_row_num_m.group(1) != current_num_m.group(1))
            )
            if pending_complete and (
                starts_next_numbered_row
                or new_row_re.match(line)
                or (next_num_m and tax_tail_re.search(line))
            ):
                flush_pending()
                pending.append(line)
            else:
                pending.append(line)
    flush_pending()
    return out


def _pdf_first_column(value: str) -> str:
    return re.split(r"\s{2,}", value.strip(), maxsplit=1)[0].strip()


_IGNORED_INVOICE_NUMBERS = {"dated", "date", "e-way", "bill", "invoice", "order", "document", "value", "amount"}
_SELLER_SKIP_RE = re.compile(
    r"\b(?:ORIGINAL|DUPLICATE|TRIPLICATE|ORIG/DUPL|DUPL/TRIP|INVOICE|DATED|DATE|TRANSPORT|PLACE OF SUPPLY|GSTIN|GST\s*-|PAN|IRN|E-WAY|"
    r"DELIVERY NOTE|MODE/TERMS|ACK|DOCUMENT TYPE|SUPPLY TYPE|PHONE|PHONES|MOBILE|[CG]IN:|EMAIL|E-MAIL|PARTY:|VNO:|PAGE\s+\d+|"
    r"SHREE\s+GANESHAYA|UDYAM|MSME|SHOP\s+NO|FLOOR|ROAD|MARKET|BUILDING|DEALERS\s+OF|BANK\s+DETAILS|PRE-AUTHENTICATED|"
    r"CUSTOMER\s+SIGNATURE)\b",
    re.I,
)
_SELLER_ADDRESS_RE = re.compile(
    r"\b(?:Address|Dist\.?|District|State|Uttar\s+Pradesh|Pin\b|Colony|Nagar|Road|Lane|Street|Bazar|City)\b|\d{5,}",
    re.I,
)
_DECL_SELLER_SKIP_RE = re.compile(
    r"\b(?:RECIPIENT|BUYER|TRANSPORTER|SUPPLIER|CONSIGNOR|CONSIGNEE|OFFICE|RECORD|AUDIT|TAX\s+PURPOSES|ONLY|THE)\b",
    re.I,
)


def _normalize_ocr_gstin(raw: str) -> str | None:
    """Repair deterministic OCR lookalikes inside a 15-character GSTIN-labeled token."""
    token = raw.strip().upper()
    if len(token) != 15:
        return None
    if _PDF_GSTIN.fullmatch(token):
        return token
    to_digit = str.maketrans({"O": "0", "Q": "0", "D": "0", "I": "1", "L": "1", "Z": "2", "S": "5", "B": "8"})
    to_alpha = str.maketrans({"0": "O", "1": "I", "2": "Z", "5": "S", "8": "B", ")": "J", "]": "J"})
    z_char = "Z" if token[13] in {"Z", "2", "7"} else token[13]
    fixed = (
        token[:2].translate(to_digit)
        + token[2:7].translate(to_alpha)
        + token[7:11].translate(to_digit)
        + token[11].translate(to_alpha)
        + token[12]
        + z_char
        + token[14]
    )
    return fixed if _PDF_GSTIN.fullmatch(fixed) else None


def _extract_pdf_gstins(text: str) -> list[str]:
    """Extract strict GSTINs plus OCR-repaired 15-char tokens explicitly labeled GST/GSTIN."""
    found = [match.upper() for match in _PDF_GSTIN.findall(text)]
    for line in text.splitlines():
        for match in re.finditer(r"\bGST(?:IN(?:\s*/?\s*UIN)?|[\s.]*No\.?)?\s*[:.\-]*\s*([A-Z0-9)\]]{15})\b", line, re.I):
            fixed = _normalize_ocr_gstin(match.group(1))
            if fixed:
                found.append(fixed)
    return list(dict.fromkeys(found))


def _valid_invoice_number(candidate: str) -> bool:
    cleaned = candidate.strip()
    return bool(cleaned) and cleaned.casefold() not in _IGNORED_INVOICE_NUMBERS and any(ch.isdigit() for ch in cleaned)


def _extract_dated_invoice_pair(value_line: str, *, allow_eway_before_date: bool = False) -> tuple[str, date | None]:
    cleaned_line = _clean_pdf_line(value_line).replace("[", " ").replace("]", " ")
    eway_dated_value = re.search(
        r"\b(?P<number>[A-Z0-9][A-Z0-9/-]*)\s+(?P<eway>\d{10,15})\s+"
        r"(?P<date>\d{1,2}[-/](?:\d{1,2}|[A-Za-z]{3,9})[-/]\d{2,4})\b",
        cleaned_line,
        re.I,
    )
    if (
        eway_dated_value
        and _valid_invoice_number(eway_dated_value.group("number"))
        and (allow_eway_before_date or len(eway_dated_value.group("eway")) == 12)
    ):
        return eway_dated_value.group("number"), _cell_date(eway_dated_value.group("date"))
    dated_value = re.search(
        r"\b(?P<number>[A-Z0-9][A-Z0-9/-]*)\s+(?P<date>\d{1,2}[-/](?:\d{1,2}|[A-Za-z]{3,9})[-/]\d{2,4})\b",
        cleaned_line,
        re.I,
    )
    if dated_value and _valid_invoice_number(dated_value.group("number")):
        return dated_value.group("number"), _cell_date(dated_value.group("date"))
    return "", None


def _pdf_header(text: str) -> dict[str, Any] | None:
    lines = text.splitlines()
    invoice_marker = next((index for index, line in enumerate(lines) if re.search(r"\b(?:TAX[\s-]+)?INVOICE\b", line, re.I)), None)
    if invoice_marker is None:
        if re.search(r"\b(?:Invoice|Bill)\s*(?:Serial\s+Number|No\.?|Number|#)\b", text, re.I) and _PDF_GSTIN.search(text):
            invoice_marker = next(
                (index for index, line in enumerate(lines) if re.search(r"\b(?:Invoice|Bill)\s*(?:Serial\s+Number|No\.?|Number|#)\b", line, re.I)),
                None,
            )
        if invoice_marker is None:
            return None

    invoice_number = ""
    invoice_date: date | None = None
    seller_name = ""
    buyer_name = ""
    seller_gstin = ""
    buyer_gstin = ""
    place_of_supply = ""
    header_hsn = ""
    invoice_match = re.search(r"\b(?:Invoice|Bill)\s*(?:Serial\s+Number|No\.?|Number|#)\s*[:.\-]*\s*([A-Z0-9][A-Z0-9/-]*)", text, re.I)
    if invoice_match and _valid_invoice_number(invoice_match.group(1)):
        invoice_number = invoice_match.group(1).strip()
    date_match = re.search(
        r"\b(?:Dated|Invoice\s+Date|Bill\s+Date)\s*[:.\-]*\s*(\d{1,2}[-/ ](?:\d{1,2}|[A-Za-z]{3,9})[-/ ]\d{2,4})",
        text,
        re.I,
    )
    if not date_match:
        date_match = re.search(
            r"(?<!Ack\s)(?<!LR\s)(?<!Note\s)\bDate\s*[:.\-]*\s*(\d{1,2}[-/ ](?:\d{1,2}|[A-Za-z]{3,9})[-/ ]\d{2,4})",
            text,
            re.I,
        )
    if date_match:
        invoice_date = _cell_date(date_match.group(1))
    if not invoice_number or invoice_date is None:
        invoice_label = re.compile(r"\b(?:Invoice|Bill)\s*(?:Serial\s+Number|No\.?|Number|#)\b", re.I)
        date_value_pattern = re.compile(
            r"\b\d{1,2}[-/ ](?:\d{1,2}|[A-Za-z]{3,9})[-/ ]\d{2,4}\b",
            re.I,
        )
        for index, line in enumerate(lines):
            if not invoice_label.search(line):
                continue
            has_eway_column = bool(re.search(r"\b(?:e[\s-]*)?Way\s+Bill\b", line, re.I))
            for value_line in lines[index + 1:index + 13]:
                pair_number, pair_date = _extract_dated_invoice_pair(
                    value_line, allow_eway_before_date=has_eway_column,
                )
                if pair_number:
                    if not invoice_number:
                        invoice_number = pair_number
                    if invoice_date is None and pair_date is not None:
                        invoice_date = pair_date
                    if invoice_number and invoice_date:
                        break
                if invoice_date is None:
                    date_value = date_value_pattern.search(value_line)
                    if date_value:
                        invoice_date = _cell_date(date_value.group())
                if not invoice_number:
                    number_value = re.fullmatch(r"\s*([A-Z0-9][A-Z0-9/-]*)\s*", value_line)
                    if number_value and _valid_invoice_number(number_value.group(1)):
                        invoice_number = number_value.group(1)
            if invoice_number and invoice_date:
                break
        if not invoice_number or invoice_date is None:
            header_end = next(
                (
                    line_index
                    for line_index in range(invoice_marker + 1, len(lines))
                    if re.search(
                        r"\b(?:GSTIN\s*/?\s*UIN|Consignee\s*\(|Buyer\s*\(|Billed\s+to|"
                        r"Sl\.?\s*(?:No|Description)|Description\s+of\s+Goods)\b",
                        lines[line_index],
                        re.I,
                    )
                ),
                min(len(lines), invoice_marker + 12),
            )
            for value_line in lines[invoice_marker + 1:header_end]:
                pair_number, pair_date = _extract_dated_invoice_pair(value_line)
                if not pair_number:
                    continue
                if not invoice_number:
                    invoice_number = pair_number
                if invoice_date is None and pair_date is not None:
                    invoice_date = pair_date
                if invoice_number and invoice_date:
                    break

    gstins = _extract_pdf_gstins(text)
    if gstins:
        seller_gstin = gstins[0]
    if len(gstins) > 1:
        buyer_gstin = gstins[1]

    legal_names: list[str] = []
    for line in lines:
        legal_names.extend(
            " ".join(match.group(1).split())
            for match in re.finditer(r"\bLegal\s+Name\s*:\s*(.+?)(?=\s{2,}|\s+\bLegal\s+Name\s*:|$)", line, re.I)
            if match.group(1).strip()
        )
    legal_names = list(dict.fromkeys(legal_names))
    if legal_names:
        seller_name = legal_names[0]
    if len(legal_names) > 1:
        buyer_name = legal_names[1]

    supplier_section = next(
        (i for i, line in enumerate(lines) if re.search(r"\bSupplier\s*\(\s*Bill\s+from\s*\)", line, re.I)),
        None,
    )
    if supplier_section is not None:
        supplier_name = next(
            (
                _pdf_first_column(line)
                for line in lines[supplier_section + 1:min(supplier_section + 5, len(lines))]
                if _pdf_first_column(line)
                and not re.search(r"\b(?:Address|GSTIN|State Name|Code)\b", _pdf_first_column(line), re.I)
            ),
            "",
        )
        supplier_gstin = next(
            (
                match.group(0).upper()
                for line in lines[supplier_section + 1:min(supplier_section + 10, len(lines))]
                for match in _PDF_GSTIN.finditer(line)
            ),
            "",
        )
        if supplier_name:
            seller_name = supplier_name
        if supplier_gstin:
            seller_gstin = supplier_gstin
        preceding_gstin = next(
            (
                match.group(0).upper()
                for line in lines[:supplier_section]
                for match in _PDF_GSTIN.finditer(line)
            ),
            "",
        )
        if preceding_gstin:
            buyer_gstin = preceding_gstin
        consignee_section = next(
            (i for i, line in enumerate(lines[:supplier_section]) if re.search(r"\bConsignee\s*\(\s*Ship\s+to\s*\)", line, re.I)),
            None,
        )
        if consignee_section is not None:
            consignee_name = next(
                (
                    _pdf_first_column(line)
                    for line in lines[consignee_section + 1:supplier_section]
                    if _pdf_first_column(line)
                    and not re.search(r"\b(?:Address|GSTIN|State Name|Code)\b", _pdf_first_column(line), re.I)
                ),
                "",
            )
            if consignee_name:
                buyer_name = consignee_name

    if not buyer_name:
        for index, line in enumerate(lines):
            if not re.search(r"\bBilled\s+to\s*:|\bBuyer\s*\(\s*Bill\s+to\s*\)|\bConsignee\s*/?\s*Buyer\b|\bBuyer\s*:|\bBILL\s+TO\s+PARTY\b|\bBILL\s+TO\b|\bDetails\s+Of\s+Receiver\b|\(\s*billed\s+to\s*\)", line, re.I):
                continue
            first_column = _pdf_first_column(line)
            inline_match = re.search(r"\b(?:Billed\s+to|Buyer)\s*:\s*(.*)$", first_column, re.I)
            buyer_name = (inline_match.group(1).strip() if inline_match else "")
            if buyer_name:
                buyer_name = re.split(r"\s+(?:Invoice|Bill)\s*(?:Serial\s+Number|No\.?|Number|#)\b", buyer_name, maxsplit=1, flags=re.I)[0].strip()
            party_lines = lines[index + 1:min(index + 12, len(lines))]
            if not buyer_name:
                buyer_name = next(
                    (
                        re.sub(r"^Name\s*:\s*", "", trimmed, flags=re.I).strip()
                        for party_line in party_lines
                        if (candidate := _pdf_first_column(party_line))
                        and (trimmed := re.split(r"\s+(?:Book|Challan|Order|Invoice|Despatch|LR/GR|Doc\.?|EWB)\b", candidate, maxsplit=1, flags=re.I)[0].strip())
                        and not re.search(r"\b(?:GSTIN|GST\s*-|GST\s+NO|ZONAL\s+BRANCH|PAN|Address|State\s*:|State\s+Name|State\s+Code|Code|Place of Supply|NOVEMBER\s+\d+|OCTOBER\s+\d+)\b", trimmed, re.I)
                    ),
                    "",
                )
            for party_line in party_lines:
                gstin_match = _PDF_GSTIN.search(party_line)
                if gstin_match and not buyer_gstin:
                    buyer_gstin = gstin_match.group(0).upper()
                    break
            break
    if not buyer_name and buyer_gstin:
        buyer_gstin_idx = next(
            (i for i in range(len(lines) - 1, -1, -1) if buyer_gstin in _extract_pdf_gstins(lines[i])),
            None,
        )
        if buyer_gstin_idx is not None:
            for prev_line in reversed(lines[max(0, buyer_gstin_idx - 4):buyer_gstin_idx]):
                candidate = _pdf_first_column(_clean_pdf_line(prev_line))
                if (
                    candidate
                    and len(re.findall(r"[A-Za-z]", candidate)) >= 4
                    and candidate.casefold() != seller_name.casefold()
                    and not _SELLER_SKIP_RE.search(candidate)
                    and not _SELLER_ADDRESS_RE.search(candidate)
                    and not re.search(r"\b(?:State\s+Name|Motor\s+Vehicle|Terms\s+of|Consignee|Buyer)\b", candidate, re.I)
                ):
                    buyer_name = candidate
                    break
    for line in lines:
        place_match = re.search(r"\bPlace\s+of\s+Supply\s*:\s*(.+)$", line, re.I)
        if place_match and not place_of_supply:
            candidate = _pdf_first_column(place_match.group(1))
            if candidate and not re.search(r"\bBill\s+To\b", candidate, re.I):
                place_of_supply = candidate
        hsn_match = re.search(r"\bHSN\s*[:.\-]+\s*(\d{4,12})\b", line, re.I)
        if hsn_match and not header_hsn:
            header_hsn = hsn_match.group(1)
        if place_of_supply and header_hsn:
            break

    first_gstin_index = next(
        (i for i, line in enumerate(lines) if _extract_pdf_gstins(line)),
        len(lines),
    )
    first_buyer_index = next(
        (
            i for i in range(invoice_marker + 1, len(lines))
            if re.search(r"\b(?:Consignee(?:\s*/?\s*Buyer)?|Buyer|Billed\s+to|BILL\s+TO)\b", lines[i], re.I)
        ),
        len(lines),
    )
    if not seller_name and invoice_marker + 1 < len(lines):
        header_limit = min(first_gstin_index, first_buyer_index)
        for line in lines[invoice_marker + 1:header_limit]:
            supplier_label = re.search(r"(?<!way\s)\b(?:Invoice|Bill)\s*(?:No\.?|Number|#)", line, re.I)
            if supplier_label:
                candidate = _pdf_first_column(line[:supplier_label.start()])
                if candidate and not _SELLER_SKIP_RE.search(candidate):
                    seller_name = candidate
                    break
        seller_search_end = min(
            first_gstin_index if first_gstin_index > invoice_marker else min(len(lines), invoice_marker + 12),
            first_buyer_index,
        )
        seller_parts: list[str] = []
        for line in lines[invoice_marker + 1:seller_search_end] if not seller_name else []:
            cells = [cell.strip() for cell in re.split(r"\s{2,}", line.strip()) if cell.strip()]
            candidate = cells[0] if cells else ""
            if len(cells) > 1 and all(cell == cell.upper() and not re.search(r"\d", cell) for cell in cells):
                candidate = " ".join(cells)
            if (
                candidate
                and candidate == candidate.upper()
                and not re.search(r"\d", candidate)
                and not _SELLER_SKIP_RE.search(candidate)
            ):
                seller_parts.append(candidate)
            elif seller_parts and re.search(r"\b(?:Invoice|Bill)\s*(?:No\.?|Number|#)", candidate, re.I):
                continue
            elif seller_parts:
                break
        if seller_parts:
            seller_name = " ".join(seller_parts[:2])
    if not seller_name and first_gstin_index < len(lines):
        window_start = max(0, first_gstin_index - 5)
        for line in reversed(lines[window_start:first_gstin_index]):
            cells = [cell.strip() for cell in re.split(r"\s{2,}", line.strip()) if cell.strip()]
            candidate = cells[0] if cells else ""
            if len(cells) > 1 and all(cell == cell.upper() and not re.search(r"\d", cell) for cell in cells):
                candidate = " ".join(cells)
            if (
                candidate
                and candidate == candidate.upper()
                and not re.search(r"\d", candidate)
                and not _SELLER_SKIP_RE.search(candidate)
            ):
                seller_name = candidate
                break
    declaration_name = ""
    for line_idx, line in enumerate(lines):
        declaration_seller = re.search(
            r"(?:\bAuthorised\s+Signatory\s+For|\bfor)\s+((?:M\s*/\s*S\s+)?[A-Z][A-Z0-9&.,'/\-\s]{2,60}?)(?:\s{2,}|$)",
            line,
            re.I,
        )
        candidate = ""
        if declaration_seller:
            candidate = " ".join(declaration_seller.group(1).split()).strip(" .:-")
        elif re.search(r"\bAuthorised\s+Signatory\s+For\s*$", line, re.I) and line_idx + 1 < len(lines):
            next_cells = [c.strip() for c in re.split(r"\s{2,}", lines[line_idx + 1].strip()) if c.strip()]
            candidate = next_cells[-1] if next_cells else ""
        if (
            candidate
            and (candidate.upper().startswith("M/S") or candidate == candidate.upper() or "authoris" in line.casefold() or "declaration" in text.casefold())
            and not _DECL_SELLER_SKIP_RE.search(candidate)
        ):
            declaration_name = candidate
            break
    if not seller_name and declaration_name:
        seller_name = declaration_name
    elif not seller_name and invoice_marker + 1 < len(lines):
        fallback_end = min(first_gstin_index, first_buyer_index, invoice_marker + 8)
        for line in lines[invoice_marker + 1:fallback_end]:
            cleaned_cells = [
                re.sub(r"^[~=|•—–\-*·.:\s]+|[~=|•—–\-*·.:\s]+$", "", cell).strip()
                for cell in re.split(r"\s{2,}", _clean_pdf_line(line).strip())
            ]
            for candidate in cleaned_cells:
                if (
                    candidate
                    and len(re.findall(r"[A-Za-z]", candidate)) >= 4
                    and not candidate.startswith("(")
                    and not _SELLER_SKIP_RE.search(candidate)
                    and not _SELLER_ADDRESS_RE.search(candidate)
                ):
                    seller_name = candidate
                    break
            if seller_name:
                break
    elif (
        seller_name
        and declaration_name
        and len(declaration_name) < len(seller_name)
        and seller_name.casefold().startswith(declaration_name.casefold() + " ")
    ):
        seller_name = declaration_name
    return {
        "number": invoice_number,
        "date": invoice_date,
        "seller_name": seller_name,
        "seller_gstin": seller_gstin,
        "buyer_name": buyer_name,
        "buyer_gstin": buyer_gstin,
        "place_of_supply": place_of_supply,
        "header_hsn": header_hsn,
    }


def _pdf_amount(value: str) -> Decimal:
    return Decimal(value.replace(",", "")).quantize(CENT, rounding=ROUND_HALF_UP)


def _pdf_summary(
    pages: list[str], expected_quantity: Decimal | None = None,
) -> tuple[Decimal, dict[str, Decimal], Decimal | None, Decimal | None, Decimal | None, bool, bool]:
    discount = Decimal("0")
    taxes: dict[str, Decimal] = {}
    printed_rounding: Decimal | None = None
    rounding_sign_ambiguous = False
    grand_total: Decimal | None = None
    grand_quantity: Decimal | None = None
    lines = [_clean_pdf_line(line) for line in "\n".join(pages).splitlines()]
    for line in lines:
        inline_bill_match = re.search(
            rf"\bBill\s+Amount\b(?!\s+in\s+words)\s*[:.\-]?\s*(?:{_PDF_CURRENCY}\s*)*({_PDF_MONEY})\b",
            line,
            re.I,
        )
        inline_tax_matches = list(
            re.finditer(
                rf"(?<!\+)(?:Input|Output)?\s*\b(IGST|CGST|SGST|SCST|CESS|VAT|TCS)\b(?!\s*\+)\s*"
                rf"(?:@?\s*\d+(?:\.\d+)?\s*%\s*)?(?:[:.\-]\s*)?(?:{_PDF_CURRENCY}\s*)*({_PDF_MONEY})(?!\s*%)",
                line,
                re.I,
            )
        )
        if inline_bill_match or len(inline_tax_matches) >= 2:
            for tax_m in inline_tax_matches:
                tax_name = tax_m.group(1).casefold()
                if tax_name == "scst":
                    tax_name = "sgst"
                taxes[tax_name] = taxes.get(tax_name, Decimal("0")) + _pdf_amount(tax_m.group(2))
            if inline_bill_match:
                grand_total = _pdf_amount(inline_bill_match.group(1))
            continue
        amount_match = re.search(rf"({_PDF_MONEY})\s*$", line)
        if not amount_match:
            bill_detail_match = re.search(
                rf"\bNew\s+Ref\s+\S+\s+(?:{_PDF_CURRENCY}\s*)*({_PDF_MONEY})\s+Dr\b",
                line,
                re.I,
            )
            if bill_detail_match:
                grand_total = _pdf_amount(bill_detail_match.group(1))
            continue
        amount = _pdf_amount(amount_match.group(1))
        discount_match = re.search(r"\b(?:Less|Add)\s*:\s*Discount\b", line, re.I)
        if discount_match:
            discount += amount
            continue
        tax_match = re.search(r"\b(?:Less|Add)\s*:?\s*(IGST|CGST|SGST|CESS|VAT|TCS)\b", line, re.I)
        if tax_match:
            tax_name = tax_match.group(1).casefold()
            taxes[tax_name] = taxes.get(tax_name, Decimal("0")) + amount
            continue
        round_match = re.search(
            r"\b(Add\s*/\s*Less|Add|Less)\s*:?\s*(?:Rou?nd(?:ed)?\s*Off|Roudoff|Roundoff)\b.*?(\(-\)|\(\+\))?",
            line,
            re.I,
        )
        if not round_match:
            round_match = re.search(
                rf"\b(?:Rou?nd(?:ed)?\s*Off|Roudoff|Roundoff)\b\s*[:.\-]?\s*(\(-\)|\(\+\))?\s*(?:{_PDF_CURRENCY}\s*)*-?{_PDF_MONEY}\s*$",
                line,
                re.I,
            )
        if not round_match:
            round_match = re.search(r"\bRO\s+(\(?-?\)?\s*" + _PDF_MONEY + r")\s*$", line, re.I)
        if round_match:
            has_less_only = (
                round_match.lastindex is not None
                and round_match.lastindex >= 1
                and round_match.group(1)
                and round_match.group(1).casefold() == "less"
            )
            has_neg_marker = (
                "(-)" in line
                or bool(re.search(rf"-\s*{_PDF_MONEY}\s*$", line))
                or (round_match.lastindex == 1 and round_match.group(1) and "-" in round_match.group(1) and "/" not in round_match.group(1))
            )
            has_add_less = bool(round_match.lastindex and round_match.group(1) and "/" in round_match.group(1))
            rounding_sign_ambiguous = has_add_less and not has_neg_marker and "(+)" not in line
            printed_rounding = -amount if (has_less_only or has_neg_marker) else amount
            continue
        total_match = re.search(r"\bGrand\s+Total\b", line, re.I)
        if total_match:
            grand_total = amount
            quantity_match = re.search(rf"\bGrand\s+Total\s+({_PDF_NUMBER})\s+[A-Z][A-Z.]*", line, re.I)
            if quantity_match:
                grand_quantity = Decimal(quantity_match.group(1).replace(",", ""))
            continue
        invoice_total_match = re.search(
            r"\b(?:Total\s+Invoice\s+(?:Amount|Value\s*\(\s*in\s+figures\s*\))|Total\s+Amount\s+Including\s+Tax(?:\s*\([^)]*\))?|Invoice\s+Value|Invoice\s+Total)\s*[:.]?\s*"
            + rf"(?:{_PDF_CURRENCY}\s*)*([-\d,]+(?:\.\d{{1,3}})?)\s*$",
            line,
            re.I,
        )
        if invoice_total_match:
            grand_total = _pdf_amount(invoice_total_match.group(1).lstrip("-"))
            continue
        simple_tax_match = re.match(r"^\s*(?:\d\s+)?(?:(?:Input|Output)\s+)?(IGST|CGST|SGST|CESS|VAT|TCS)(?:\s+|@)", line, re.I)
        if simple_tax_match:
            tax_name = simple_tax_match.group(1).casefold()
            taxes[tax_name] = taxes.get(tax_name, Decimal("0")) + amount
            continue
        tally_total_match = re.match(
            rf"^\s*Total\s+({_PDF_NUMBER})(?:\s*[A-Z][A-Z.]*)?\s+(?:{_PDF_CURRENCY}\s*)*{_PDF_MONEY}\s*$",
            line,
            re.I,
        )
        if tally_total_match:
            grand_total = amount
            grand_quantity = Decimal(tally_total_match.group(1).replace(",", ""))

    inferred_grand_total = False
    if grand_total is None and expected_quantity is not None:
        item_patterns = (
            _PDF_ITEM, _PDF_TALLY_ITEM_LIST_PRICE, _PDF_TALLY_ITEM,
            _PDF_TALLY_ITEM_NO_HSN, _PDF_BOX_QTY_ITEM, _PDF_PACK_PCS_ITEM, _PDF_PACK_PCS_MTS_ITEM,
        )
        total_quantity_pattern = re.compile(
            rf"(?<![\d.,])(?P<quantity>{_PDF_NUMBER})\s*(?P<unit>[A-Z][A-Z.]*)\b",
            re.I,
        )
        for line in lines:
            if any(pattern.match(line) for pattern in item_patterns):
                continue
            quantity_match = total_quantity_pattern.search(line)
            amount_match = re.search(rf"({_PDF_MONEY})\s*$", line)
            if not quantity_match or not amount_match:
                continue
            quantity = Decimal(quantity_match.group("quantity").replace(",", ""))
            if quantity == expected_quantity:
                grand_total = _pdf_amount(amount_match.group(1))
                grand_quantity = quantity
                inferred_grand_total = True
                break
    return discount, taxes, printed_rounding, grand_total, grand_quantity, inferred_grand_total, rounding_sign_ambiguous


_WORDS_UNITS = {
    "zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9,
    "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14, "fifteen": 15, "sixteen": 16,
    "seventeen": 17, "eighteen": 18, "nineteen": 19,
    "twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90,
}
_WORDS_SCALES = {"hundred": 100, "thousand": 1000, "lakh": 100000, "lac": 100000, "crore": 10000000}


def _parse_indian_words_amount(words: str) -> Decimal | None:
    cleaned = re.sub(r"[-/,]", " ", words.casefold())
    cleaned = re.sub(r"\b(?:rupees|only|and|inr|rs)\b", " ", cleaned)
    tokens = [tok for tok in cleaned.split() if tok]
    if not tokens:
        return None
    total = 0
    current = 0
    matched_any = False
    for tok in tokens:
        if tok in _WORDS_UNITS:
            current += _WORDS_UNITS[tok]
            matched_any = True
        elif tok == "hundred":
            current = (current or 1) * 100
            matched_any = True
        elif tok in _WORDS_SCALES:
            total += (current or 1) * _WORDS_SCALES[tok]
            current = 0
            matched_any = True
        else:
            return None
    if not matched_any:
        return None
    return Decimal(total + current).quantize(CENT)


def _pdf_amount_from_words(pages: list[str]) -> Decimal | None:
    lines = [_clean_pdf_line(line) for line in "\n".join(pages).splitlines()]
    for index, line in enumerate(lines):
        if re.search(r"\bTax\s+Amount\s*\(", line, re.I):
            continue
        is_bill_words_label = bool(re.search(r"\b(?:Bill\s+Amount|Amount\s+Chargeable)\s*(?:\(\s*in\s+words\s*\)|in\s+words)\b", line, re.I))
        inline = re.search(r"(?:Rs\.?|INR)\s+([A-Za-z][A-Za-z\s-]+?)\s+Only\b", line, re.I)
        if inline:
            parsed = _parse_indian_words_amount(inline.group(1))
            if parsed and parsed > 0:
                return parsed
        if is_bill_words_label:
            for probe in lines[index + 1:index + 3]:
                m = re.search(r"(?:Rs\.?|INR)\s+([A-Za-z][A-Za-z\s-]+?)\s+Only\b", probe, re.I)
                if m:
                    parsed = _parse_indian_words_amount(m.group(1))
                    if parsed and parsed > 0:
                        return parsed
    return None


def _pdf_summary_tax_boxes(pages: list[str]) -> list[tuple[Decimal, Decimal, Decimal]]:
    """Extract (tax_rate, taxable_amount, tax_amount) rows from summary tax tables."""
    lines = [_clean_pdf_line(line) for line in "\n".join(pages).splitlines()]
    out: list[tuple[Decimal, Decimal, Decimal]] = []
    row_re = re.compile(
        rf"^\s*(\d{{1,2}}(?:\.\d{{1,2}})?)\s+({_PDF_MONEY})\s+({_PDF_MONEY})\b",
    )
    for index, line in enumerate(lines):
        if not re.search(r"\bTxbl\b.*\bTax\s*Amt\b", line, re.I):
            continue
        for probe in lines[index + 1:index + 4]:
            m = row_re.match(probe)
            if not m:
                continue
            rate = Decimal(m.group(1))
            taxable = _pdf_amount(m.group(2))
            tax_amt = _pdf_amount(m.group(3))
            if Decimal("0") < rate <= Decimal("40") and taxable > 0 and tax_amt > 0:
                if abs(taxable * rate / Decimal("100") - tax_amt) <= max(Decimal("0.50"), taxable * Decimal("0.001")):
                    out.append((rate, taxable, tax_amt))
    return out


def _pdf_service_rows_from_text(page_text: str) -> list[dict[str, str]]:
    """Fallback service/summary row parser for OCR text and scanned invoices without table objects."""
    out: list[dict[str, str]] = []
    lines = [_clean_pdf_line(line) for line in page_text.splitlines()]
    summary_row_re = re.compile(
        rf"^\s*\d{{1,3}}\s+(?P<desc>.+?)\s+(?P<taxable>{_PDF_MONEY})\s+"
        rf"\d+(?:\.\d+)?\s*%\s+(?P<cgst>{_PDF_MONEY})\s+"
        rf"\d+(?:\.\d+)?\s*%\s+(?P<sgst>{_PDF_MONEY})\s+"
        rf"(?:{_PDF_CURRENCY}\s*)*(?P<total>{_PDF_MONEY})\s*$",
        re.I,
    )
    sac_row_re = re.compile(rf"(?P<sac>\d{{6,8}})\s+(?:Yes|No)\s+(?P<taxable>{_PDF_MONEY})(?P<rest>.*)$", re.I)

    for index, line in enumerate(lines):
        m = summary_row_re.match(line)
        if m:
            taxable_val = _pdf_amount(m.group("taxable"))
            desc = " ".join(m.group("desc").split())
            if taxable_val > 0 and desc and not re.fullmatch(r"(?:sub\s+|grand\s+)?total", desc, re.I):
                out.append({
                    "description": desc,
                    "taxable": str(taxable_val),
                    "cgst": str(_pdf_amount(m.group("cgst"))),
                    "sgst": str(_pdf_amount(m.group("sgst"))),
                    "total": str(_pdf_amount(m.group("total"))),
                })
            continue
        sac_match = sac_row_re.search(line)
        if sac_match:
            taxable_val = _pdf_amount(sac_match.group("taxable"))
            if taxable_val <= 0:
                continue
            desc = " ".join(line[:sac_match.start()].split())
            if not desc and index > 0:
                desc = " ".join(lines[index - 1].split())
            nums = [n.replace(",", "") for n in re.findall(rf"(?<!\d){_PDF_MONEY}(?!\d)", sac_match.group("rest"))]
            if len(nums) < 4 and index + 1 < len(lines):
                nums.extend(n.replace(",", "") for n in re.findall(rf"(?<!\d){_PDF_MONEY}(?!\d)", lines[index + 1]))
            record: dict[str, str] = {"description": desc or f"SAC {sac_match.group('sac')}", "taxable": str(taxable_val)}
            if nums:
                total_val = _pdf_amount(nums[-1])
                tax_diff = total_val - taxable_val
                if tax_diff > 0 and len(nums) >= 4:
                    igst_cand = _pdf_amount(nums[-2])
                    cgst_cand = _pdf_amount(nums[-4]) if len(nums) >= 5 else Decimal("0")
                    sgst_cand = _pdf_amount(nums[-6]) if len(nums) >= 7 else (_pdf_amount(nums[0]) if len(nums) == 5 else Decimal("0"))
                    if abs(igst_cand - tax_diff) <= Decimal("0.05") and igst_cand > 0:
                        record["igst"] = str(igst_cand)
                    elif abs((cgst_cand + sgst_cand) - tax_diff) <= Decimal("0.05"):
                        record["cgst"] = str(cgst_cand)
                        record["sgst"] = str(sgst_cand)
                record["total"] = str(total_val)
            out.append(record)
    return out


def _is_eway_bill_page(page_text: str) -> bool:
    """Return whether a PDF/OCR page is a standalone e-Way Bill (not a Tax Invoice)."""
    lines = [line.strip() for line in page_text.splitlines() if line.strip()]
    if not lines:
        return False
    header_probe = re.sub(r"\bDocument\s+Type\s*[:.\-]*\s*(?:Tax\s+)?Invoice\b", "", page_text, flags=re.I)
    header_probe = re.sub(r"\be[\s-]*Way\s+Bill(?:\s*(?:No\.?|Number|#))?\b", "", header_probe, flags=re.I)
    has_invoice_header = bool(
        re.search(r"\b(?:Tax\s+Invoice|e-Tax\s+Invoice|Invoice\s+(?:Serial\s+Number|No\.?|Number|#)|Bill\s+No\.?)\b", header_probe, re.I)
    )
    if has_invoice_header:
        return False
    top_title = any(re.fullmatch(r"e[\s-]*Way\s+Bill(?:\s+System|\s+Slip)?", line, re.I) for line in lines[:8])
    has_eway_fields = bool(
        re.search(r"\bE[\s-]*Way\s+Bill\s*(?:No\.?|Number)\b", page_text, re.I)
        and (
            re.search(r"\bE[\s-]*Way\s+Bill\s+Date\b", page_text, re.I)
            or (
                re.search(r"\bPart\s*-\s*A\b", page_text, re.I)
                and re.search(r"\bPart\s*-\s*B\b|\bGSTIN\s+of\s+Supplier\b|\bReason\s+for\s+Transportation\b", page_text, re.I)
            )
        )
    )
    return top_title or has_eway_fields


def _extract_pdf_inventory_items(
    group_pages: list[str],
    *,
    header_hsn: str = "",
) -> tuple[list[InventoryLine], list[int], list[str]]:
    """Extract stock-item rows from invoice page text using built-in PDF item matchers."""
    inventory: list[InventoryLine] = []
    item_numbers: list[int] = []
    errors: list[str] = []
    for page_number, page_text in enumerate(group_pages, start=1):
        for line in _merge_wrapped_invoice_lines(page_text):
            normalized_line = re.sub(
                r"(\d)\.(\d{3}\.\d{2,3})\b",
                r"\1,\2",
                _clean_pdf_line(line).replace("[", " ").replace("]", " "),
            )
            match = (
                _PDF_ITEM.match(normalized_line)
                or _PDF_TALLY_ITEM_LIST_PRICE.match(normalized_line)
                or _PDF_TALLY_ITEM.match(normalized_line)
                or _PDF_TALLY_ITEM_NO_HSN.match(normalized_line)
                or _PDF_BOX_QTY_ITEM.match(normalized_line)
                or _PDF_NET_RATE_TAX_ITEM.match(normalized_line)
                or _PDF_SHIV_FOOTWEAR_ITEM.match(normalized_line)
            )
            lancer_mode = False
            pack_pcs_mode = False
            pcs_mts_mode = False
            tally_ocr_mode = False
            shiv_footwear_mode = match is not None and _PDF_SHIV_FOOTWEAR_ITEM.match(normalized_line) is not None
            if match is None:
                match = _PDF_LANCER_FOOTWEAR_ITEM.match(normalized_line)
                lancer_mode = match is not None
            if match is None:
                match = _PDF_PACK_PCS_ITEM.match(normalized_line)
                pack_pcs_mode = match is not None
            if match is None:
                match = _PDF_PACK_PCS_MTS_ITEM.match(normalized_line)
                pcs_mts_mode = match is not None
            if match is None:
                match = _PDF_TALLY_ITEM_LIST_PRICE_OCR.match(normalized_line)
                tally_ocr_mode = match is not None
            if not match:
                continue
            try:
                price = _template_amount(match.group("price"), page_number, "Price", places=4)
                amount = _template_amount(match.group("amount"), page_number, "Amount", round_extra=True)
                if pcs_mts_mode:
                    pcs_qty = _template_amount(match.group("pcs"), page_number, "Quantity", places=4)
                    mts_qty = _template_amount(match.group("mts"), page_number, "Quantity", places=4)
                    if pcs_qty > 0 and abs(pcs_qty * price - amount) <= max(Decimal("1.00"), amount * Decimal("0.01")):
                        quantity, unit_raw = pcs_qty, "Pcs"
                    elif mts_qty > 0 and abs(mts_qty * price - amount) <= max(Decimal("1.00"), amount * Decimal("0.01")):
                        quantity, unit_raw = mts_qty, "Mts"
                    else:
                        continue
                else:
                    quantity = _template_amount(match.group("quantity"), page_number, "Quantity", places=4)
                    if tally_ocr_mode and not match.group("number"):
                        if quantity <= 0 or price <= 0 or abs(quantity * price - amount) > max(Decimal("1.00"), amount * Decimal("0.01")):
                            continue
                    if lancer_mode:
                        unit_raw = "PRS"
                    elif pack_pcs_mode:
                        if quantity <= 0 or abs(quantity * price - amount) > max(Decimal("1.00"), amount * Decimal("0.01")):
                            continue
                        unit_raw = "Pcs"
                    else:
                        unit_raw = match.group("unit")
            except (ValueError, InvalidOperation) as exc:
                errors.append(str(exc) if isinstance(exc, ValueError) else f"Page {page_number}: an item amount is not a number.")
                continue
            unit = unit_raw.rstrip(".")
            if unit.casefold() in {"pc", "pcs", "piece", "pieces"}:
                unit = "Pcs"
            item_numbers.append(int(match.group("number")) if match.groupdict().get("number") else len(inventory) + 1)
            hsn_val = match.groupdict().get("hsn") or (header_hsn if (pack_pcs_mode or pcs_mts_mode) else "")
            raw_tax_rate = match.groupdict().get("tax_rate")
            raw_taxable = match.groupdict().get("taxable")
            raw_amount = match.group("amount")
            if raw_taxable:
                taxable_amt = _template_amount(raw_taxable, page_number, "Taxable Amount", round_extra=True)
                amount_decimals = len(raw_amount.split(".")[1]) if "." in raw_amount else 0
                taxable_decimals = len(raw_taxable.split(".")[1]) if "." in raw_taxable else 0
                if amount_decimals < 2 and taxable_decimals == 2 and abs(taxable_amt - amount) <= Decimal("0.10"):
                    amount = taxable_amt
            gst_rate_val = _template_amount(raw_tax_rate, page_number, "GST Rate") if raw_tax_rate else None
            inventory.append(
                InventoryLine(
                    stock_item=(
                        " ".join(f"{match.group('description')} {match.group('size')}".split())
                        if shiv_footwear_mode
                        else " ".join(match.group("description").split())
                    ),
                    quantity=quantity,
                    unit=unit,
                    rate=price,
                    amount=amount,
                    direction="",
                    hsn_code=hsn_val,
                    gst_rate=gst_rate_val,
                )
            )
    return inventory, item_numbers, errors


def parse_invoice_pdf_pages(
    pages: list[str],
    name_hint: str,
    target_company_gstin: str | None = None,
    voucher_type: str | None = None,
    service_rows: list[list[dict[str, str]]] | None = None,
) -> Parsed:
    if not pages or not any(page.strip() for page in pages):
        raise DocumentError(422, "This PDF has no extractable text. Scanned or image-only PDFs are not supported for invoice import yet.")
    if len(pages) > MAX_PDF_PAGES:
        raise DocumentError(422, f"The PDF has more than {MAX_PDF_PAGES} pages; split it into smaller files.")
    if sum(map(len, pages)) > MAX_PDF_TEXT_CHARS:
        raise DocumentError(422, "The PDF contains too much text to import at once; split it into smaller files.")

    groups: list[tuple[dict[str, Any], list[str], list[dict[str, str]]]] = []
    skipped_eway_pages = 0
    for page_index, page_text in enumerate(pages):
        if _is_eway_bill_page(page_text):
            skipped_eway_pages += 1
            continue
        page_services = service_rows[page_index] if service_rows and page_index < len(service_rows) else []
        header = _pdf_header(page_text)
        if header is None:
            if groups:
                groups[-1][1].append(page_text)
                groups[-1][2].extend(page_services)
            continue
        if not header["number"] or header["date"] is None:
            raise DocumentError(422, "A tax-invoice page is missing its invoice number or date; it cannot be safely grouped.")
        key = (
            header["number"].casefold(), header["date"], header["seller_gstin"], header["buyer_gstin"],
        )
        if groups and groups[-1][0]["key"] == key:
            groups[-1][1].append(page_text)
            groups[-1][2].extend(page_services)
        else:
            header["key"] = key
            groups.append((header, [page_text], list(page_services)))
    if not groups:
        if skipped_eway_pages:
            raise DocumentError(422, "Only e-Way Bill pages were found in this PDF; upload a Tax Invoice PDF to import.")
        raise DocumentError(422, "This text-based PDF does not contain a supported tax-invoice layout.")
    if len(groups) > MAX_VOUCHERS:
        raise DocumentError(422, f"The PDF has more than {MAX_VOUCHERS} invoices; split the file.")

    requested_type = (voucher_type or "").strip().casefold()
    if requested_type and requested_type not in {"sales", "purchase"}:
        raise DocumentError(422, "For PDF invoice imports, voucher_type must be Sales or Purchase.")
    explicit_type = {"sales": "Sales", "purchase": "Purchase"}.get(requested_type)
    company_gstin = (target_company_gstin or "").strip().upper()
    out = Parsed(vouchers=[])

    for index, (header, group_pages, group_services) in enumerate(groups, start=1):
        inventory, item_numbers, errors = _extract_pdf_inventory_items(
            group_pages,
            header_hsn=str(header.get("header_hsn", "")),
        )
        if not inventory and not group_services:
            for page_text in group_pages:
                group_services.extend(_pdf_service_rows_from_text(page_text))
        if not inventory and not group_services:
            raise DocumentError(422, f"Could not find supported item rows in invoice '{header['number']}'.")
        if item_numbers != list(range(1, len(item_numbers) + 1)):
            errors.append("Invoice item numbering is not continuous; review the PDF before posting.")

        selected_type = explicit_type
        matched_supplier = bool(company_gstin and company_gstin == header["seller_gstin"])
        matched_customer = bool(company_gstin and company_gstin == header["buyer_gstin"])
        direction_known = False
        if selected_type is None and matched_supplier != matched_customer:
            selected_type = "Sales" if matched_supplier else "Purchase"
            direction_known = True
        elif selected_type is None:
            selected_type = "Purchase"
        is_purchase = selected_type == "Purchase"
        for item in inventory:
            item.direction = "in" if is_purchase else "out"
            item.accounting_ledger_candidates = _MAIN_LEDGER_CANDIDATES[selected_type]

        if explicit_type is None and not direction_known:
            errors.append(
                "Choose Sales or Purchase for this PDF. The selected Tally company GSTIN does not uniquely match the invoice supplier or customer."
            )
        if not header["seller_name"]:
            errors.append("Could not read the invoice supplier name.")
        party = header["seller_name"] if is_purchase else header["buyer_name"]
        party_gstin = header["seller_gstin"] if is_purchase else header["buyer_gstin"]
        if not party:
            errors.append("Could not read the invoice party name.")

        gross = (
            sum((item.amount for item in inventory), Decimal("0"))
            if inventory
            else sum((_pdf_amount(row["taxable"]) for row in group_services), Decimal("0"))
        )
        expected_quantity = sum((item.quantity for item in inventory), Decimal("0")) if inventory else None
        discount, taxes, printed_rounding, grand_total, grand_quantity, inferred_grand_total, rounding_sign_ambiguous = _pdf_summary(
            group_pages, expected_quantity,
        )
        tax_box_rows = _pdf_summary_tax_boxes(group_pages)
        if len(tax_box_rows) == 1:
            for item in inventory:
                if item.gst_rate is None:
                    item.gst_rate = tax_box_rows[0][0]
        if not taxes and tax_box_rows and not group_services:
            box_tax_total = sum((row[2] for row in tax_box_rows), Decimal("0"))
            is_interstate = bool(
                header["seller_gstin"]
                and header["buyer_gstin"]
                and header["seller_gstin"][:2] != header["buyer_gstin"][:2]
            )
            if is_interstate:
                taxes = {"igst": box_tax_total}
            else:
                cgst = (box_tax_total / Decimal("2")).quantize(CENT, rounding=ROUND_HALF_UP)
                taxes = {"cgst": cgst, "sgst": box_tax_total - cgst}
        if not group_services:
            words_total = _pdf_amount_from_words(group_pages)
            if words_total is not None:
                expected_no_round = gross - discount + sum(taxes.values(), Decimal("0"))
                if (
                    grand_total is None
                    or (grand_total < gross and abs(words_total - expected_no_round) <= Decimal("1.00"))
                    or (
                        abs(grand_total - expected_no_round) > Decimal("1.00")
                        and abs(words_total - expected_no_round) <= Decimal("1.00")
                    )
                ):
                    grand_total = words_total
        if inferred_grand_total:
            out.warnings.append(
                f"Invoice '{header['number']}' grand total could not be matched by its label and was inferred from another row with the same extracted quantity; verify it against the original."
            )
        if group_services:
            taxes = {
                tax: sum((_pdf_amount(row.get(tax, "0")) for row in group_services), Decimal("0"))
                for tax in ("cgst", "sgst", "igst", "cess")
            }
            taxes = {tax: amount for tax, amount in taxes.items() if amount}
        if grand_total is None:
            raise DocumentError(422, f"Could not read the grand total for invoice '{header['number']}'.")
        if discount > gross:
            errors.append("Invoice discount is greater than the total item amount.")
        tax_total = sum(taxes.values(), Decimal("0"))
        calculated_rounding = grand_total - (gross - discount + tax_total)
        if printed_rounding is None:
            rounding = calculated_rounding if abs(calculated_rounding) <= Decimal("1.00") else Decimal("0")
        else:
            if (
                rounding_sign_ambiguous
                and printed_rounding > 0
                and abs(-printed_rounding - calculated_rounding) <= Decimal("0.02")
                and abs(printed_rounding - calculated_rounding) > Decimal("0.02")
            ):
                printed_rounding = -printed_rounding
            rounding = printed_rounding
            if abs(rounding - calculated_rounding) > Decimal("0.02"):
                errors.append("Invoice round-off does not reconcile with the item, discount, tax, and grand-total amounts.")
        if abs(gross - discount + tax_total + rounding - grand_total) > Decimal("0.02"):
            errors.append(
                f"Invoice totals do not reconcile: items {gross}, discount {discount}, tax {tax_total}, "
                f"round-off {rounding}, grand total {grand_total}."
            )
        if grand_quantity is not None and grand_quantity != sum((item.quantity for item in inventory), Decimal("0")):
            errors.append("Printed invoice quantity does not match the extracted item rows.")

        draft = Draft(
            index=index,
            voucher_type=selected_type,
            date=header["date"],
            reference=header["number"],
            narration=f"{selected_type} invoice {header['number']}",
            party=party,
            supplier_reference=header["number"] if is_purchase else None,
            gstin=party_gstin,
            place_of_supply=header["place_of_supply"],
            seller_name=header["seller_name"],
            seller_gstin=header["seller_gstin"],
            buyer_name=header["buyer_name"],
            buyer_gstin=header["buyer_gstin"],
            invoice_total=grand_total,
            inventory=inventory,
            errors=errors,
        )
        if gross:
            draft.lines.append(Line(_MAIN_LEDGER_CANDIDATES[selected_type][0], gross, is_purchase,
                                    ledger_candidates=_MAIN_LEDGER_CANDIDATES[selected_type],
                                    is_inventory_accounting=bool(inventory)))
        if discount:
            discount_candidates = (
                ("Discount Received", "Purchase Discount", "Discount")
                if is_purchase else ("Discount Allowed", "Sales Discount", "Discount")
            )
            draft.lines.append(Line(discount_candidates[0], discount, not is_purchase, ledger_candidates=discount_candidates))
        for tax_name, amount in taxes.items():
            if amount:
                candidates = _tax_candidates(selected_type, tax_name)
                draft.lines.append(Line(candidates[0], amount, is_purchase, ledger_candidates=candidates))
        if rounding:
            rounding_candidates = ("Round Off", "Rounding Off", "Rounded Off")
            rounding_debit = (rounding < 0 and not is_purchase) or (rounding > 0 and is_purchase)
            draft.lines.append(Line(rounding_candidates[0], abs(rounding), rounding_debit, ledger_candidates=rounding_candidates))
        if party and grand_total > 0:
            draft.lines.append(Line(party, grand_total, not is_purchase, is_party=True))
        validate(draft)
        out.vouchers.append(draft)

    return out


def _pdf_service_rows(tables: list[list[list[str | None]]]) -> list[dict[str, str]]:
    out: list[dict[str, str]] = []

    def amount(value: str | None) -> str:
        if not value:
            return "0"
        match = re.search(r"-?\d[\d,]*(?:\.\d+)?", value)
        return match.group(0).replace(",", "") if match else "0"

    for table in tables:
        if not table:
            continue
        header_index = next(
            (
                i for i, row in enumerate(table)
                if any("description of service" in (cell or "").casefold() for cell in row)
                and any("taxable" in (cell or "").casefold() for cell in row)
            ),
            None,
        )
        if header_index is None:
            continue

        header = table[header_index]
        taxable_index = next(i for i, cell in enumerate(header) if "taxable" in (cell or "").casefold())
        tax_indices: dict[str, int] = {}
        for tax in ("sgst", "cgst", "igst", "cess"):
            tax_index = next((i for i, cell in enumerate(header) if tax in (cell or "").casefold()), None)
            if tax_index is not None:
                tax_indices[tax] = tax_index + 1
        total_index = next(
            (i for i, cell in enumerate(header) if "total" in (cell or "").casefold() and "amount" in (cell or "").casefold()),
            None,
        )
        for row in table[header_index + 1:]:
            if len(row) <= taxable_index or not (row[0] or "").strip():
                continue
            description = " ".join((row[0] or "").split())
            if re.search(r"\btotal\b", description, re.I):
                continue
            taxable = amount(row[taxable_index])
            if taxable == "0":
                continue
            record = {"description": description, "taxable": taxable}
            for tax, tax_index in tax_indices.items():
                record[tax] = amount(row[tax_index]) if tax_index < len(row) else "0"
            if total_index is not None:
                record["total"] = amount(row[total_index]) if total_index < len(row) else "0"
            out.append(record)
    return out


def _page_needs_ocr(page: Any) -> bool:
    non_ws = len(re.sub(r"\s+", "", page.extract_text() or ""))
    if non_ws < 20:
        return True
    if non_ws < 500:
        page_area = float((getattr(page, "width", 0) or 0) * (getattr(page, "height", 0) or 0))
        images = getattr(page, "images", None) or []
        if page_area > 0 and any(
            float(im.get("width", 0) or 0) * float(im.get("height", 0) or 0) / page_area >= 0.25
            for im in images
        ):
            return True
    return False


def pdf_requires_ocr(data: bytes) -> bool:
    """Return whether any invoice PDF page lacks enough embedded text to parse as a text PDF."""
    try:
        import pdfplumber
    except ImportError as exc:
        raise DocumentError(503, "PDF invoice import needs the 'pdfplumber' package on the server.") from exc
    try:
        with pdfplumber.open(io.BytesIO(data)) as pdf:
            if len(pdf.pages) > MAX_PDF_PAGES:
                raise DocumentError(422, f"The PDF has more than {MAX_PDF_PAGES} pages; split it into smaller files.")
            return any(_page_needs_ocr(page) for page in pdf.pages)
    except DocumentError:
        raise
    except Exception as exc:
        logger.exception("Could not classify invoice PDF text")
        raise DocumentError(422, "The PDF could not be read. Upload a valid, unencrypted PDF and try again.") from exc


def parse_invoice_pdf(
    data: bytes,
    name_hint: str,
    target_company_gstin: str | None = None,
    voucher_type: str | None = None,
) -> Parsed:
    try:
        import pdfplumber
    except ImportError as exc:
        raise DocumentError(503, "PDF invoice import needs the 'pdfplumber' package on the server.") from exc
    try:
        with pdfplumber.open(io.BytesIO(data)) as pdf:
            if len(pdf.pages) > MAX_PDF_PAGES:
                raise DocumentError(422, f"The PDF has more than {MAX_PDF_PAGES} pages; split it into smaller files.")
            pages: list[str] = []
            services: list[list[dict[str, str]]] = []
            total_chars = 0
            for page in pdf.pages:
                page_text = page.extract_text(layout=True) or ""
                total_chars += len(page_text)
                if total_chars > MAX_PDF_TEXT_CHARS:
                    raise DocumentError(422, "The PDF contains too much text to import at once; split it into smaller files.")
                pages.append(page_text)
                services.append(_pdf_service_rows(page.extract_tables()))
    except DocumentError:
        raise
    except Exception as exc:
        logger.exception("Could not extract invoice text from PDF")
        raise DocumentError(422, "The PDF could not be read. Upload a valid, unencrypted PDF and try again.") from exc
    return parse_invoice_pdf_pages(pages, name_hint, target_company_gstin, voucher_type, services)


def parse_invoice_pdf_template(
    data: bytes, mapping: dict[str, str], name_hint: str, voucher_type: str | None = None
) -> Parsed:
    """Parse one selectable-text PDF invoice (single or multi-page/multi-bill) using saved template rules."""
    try:
        import pdfplumber
    except ImportError as exc:
        raise DocumentError(503, "PDF invoice import needs the 'pdfplumber' package on the server.") from exc
    pages: list[str] = []
    page_tables: list[list[list[list[str | None]]]] = []
    try:
        with pdfplumber.open(io.BytesIO(data)) as pdf:
            if len(pdf.pages) > MAX_PDF_PAGES:
                raise DocumentError(422, f"The PDF has more than {MAX_PDF_PAGES} pages; split it and try again.")
            for page in pdf.pages:
                pages.append(page.extract_text() or "")
                tables_on_page: list[list[list[str | None]]] = []
                extract_tables = getattr(page, "extract_tables", None)
                if callable(extract_tables):
                    for table in extract_tables() or []:
                        if table:
                            tables_on_page.append(table)
                page_tables.append(tables_on_page)
    except DocumentError:
        raise
    except Exception as exc:
        logger.exception("Could not read a custom-mapped invoice PDF")
        raise DocumentError(422, "The PDF could not be read. Check that it is not damaged or password-protected.") from exc
    return parse_invoice_pdf_template_pages(pages, mapping, name_hint, voucher_type, page_tables=page_tables)


_PDF_DATE_TOKEN_RE = re.compile(
    r"\b(\d{4}-\d{2}-\d{2}|\d{1,2}[./-]\d{1,2}[./-]\d{2,4}|\d{1,2}[\s-][A-Za-z]{3}[\s-]\d{2,4})\b"
)
_PDF_AMOUNT_TOKEN_RE = re.compile(
    r"^([+-]?\s*(?:Rs\.?|₹)?\s*(?:\d[\d,]*|\.\d{1,2})(?:\.\d{1,2})?)",
    re.IGNORECASE,
)
_PDF_NEXT_LABEL_RE = re.compile(r"\s+[A-Za-z][A-Za-z0-9.&/() -]{1,28}\s*:")


def _extract_pdf_template_value(spec: str, lines: list[str], mode: str = "text") -> str:
    """Extract a PDF template field value using `=literal`, `@after:header`, or line/mid-line label matching."""
    raw_spec = (spec or "").strip()
    if not raw_spec:
        return ""
    if raw_spec.startswith("="):
        return raw_spec[1:].strip()
    if raw_spec.casefold().startswith("@after:"):
        header = raw_spec[7:].strip().casefold()
        if not header:
            return ""
        for idx, line in enumerate(lines[:-1]):
            if header in line.casefold():
                return lines[idx + 1].strip()
        return ""

    label = raw_spec.rstrip(":#- ")
    if not label:
        return ""
    sep = r"(?:\s*[:#]\s*|\s+-\s+|\s+)" if mode == "amount" else r"(?:\s*[:#-]\s*|\s+)"
    patterns = (
        re.compile(rf"^\s*{re.escape(label)}{sep}(.+)$", re.IGNORECASE),
        re.compile(rf"(?:^|\s){re.escape(label)}{sep}(.+)$", re.IGNORECASE),
    )
    for pattern in patterns:
        for line in lines:
            match = pattern.search(line)
            if not match:
                continue
            tail = match.group(1).strip()
            if not tail:
                continue
            if mode == "date":
                date_match = _PDF_DATE_TOKEN_RE.search(tail)
                if date_match:
                    return date_match.group(1).strip()
                continue
            if mode == "amount":
                amount_match = _PDF_AMOUNT_TOKEN_RE.match(tail)
                if amount_match:
                    cleaned = amount_match.group(1).replace("₹", "").replace("Rs.", "").replace("Rs", "").replace(" ", "").strip()
                    if cleaned.startswith("."):
                        cleaned = "0" + cleaned
                    elif cleaned.startswith("-."):
                        cleaned = "-0" + cleaned[1:]
                    return cleaned
                continue
            if mode == "number":
                next_label = _PDF_NEXT_LABEL_RE.search(tail)
                trimmed = tail[:next_label.start()].strip() if next_label else tail
                if trimmed:
                    return trimmed
                continue
            next_label = _PDF_NEXT_LABEL_RE.search(tail)
            trimmed = tail[:next_label.start()].strip() if next_label else tail
            if trimmed:
                return trimmed
    return ""


def _parse_signed_template_amount(raw: str, field_title: str) -> Decimal:
    cleaned = raw.replace("₹", "").replace("Rs.", "").replace("Rs", "").replace(",", "").strip()
    if cleaned.startswith("+"):
        cleaned = cleaned[1:].strip()
    negative = cleaned.startswith("-")
    unsigned = cleaned[1:].strip() if negative else cleaned
    amount = _template_amount(unsigned, 1, field_title)
    return -amount if negative else amount


def _extract_inventory_from_pdf_tables(tables: list[list[list[str | None]]]) -> list[InventoryLine]:
    """Extract stock items from pdfplumber-detected grid tables when headers look like invoice items."""
    items: list[InventoryLine] = []
    for table in tables:
        if len(table) < 2:
            continue
        header_idx: int | None = None
        col_map: dict[str, int] = {}
        for idx, row in enumerate(table[:5]):
            cells = [" ".join(str(c or "").split()).casefold() for c in row]
            found: dict[str, int] = {}
            for col_i, cell in enumerate(cells):
                if not cell:
                    continue
                code_header = any(k in cell for k in (
                    "product code", "item code", "part no", "part number", "sku",
                ))
                if any(k in cell for k in ("description", "particulars", "item", "goods", "product")) and not code_header and "desc" not in found:
                    found["desc"] = col_i
                elif code_header and "product_code" not in found:
                    found["product_code"] = col_i
                elif any(k in cell for k in ("hsn", "sac")) and "hsn" not in found:
                    found["hsn"] = col_i
                elif any(k in cell for k in ("qty", "quantity")) and "qty" not in found:
                    found["qty"] = col_i
                elif any(k in cell for k in ("rate", "price")) and "rate" not in found:
                    found["rate"] = col_i
                elif any(k in cell for k in ("taxable", "amount", "value")) and "amount" not in found:
                    found["amount"] = col_i
            if "desc" in found and "amount" in found and ("qty" in found or "rate" in found):
                header_idx = idx
                col_map = found
                break
        if header_idx is None:
            continue
        for row in table[header_idx + 1:]:
            desc = " ".join(str(row[col_map["desc"]] or "").split()) if col_map["desc"] < len(row) else ""
            if not desc or re.search(r"\b(?:total|grand\s+total|sub\s*total)\b", desc, re.I):
                continue
            raw_amt = str(row[col_map["amount"]] or "") if col_map["amount"] < len(row) else ""
            raw_qty = str(row[col_map["qty"]] or "") if "qty" in col_map and col_map["qty"] < len(row) else ""
            raw_rate = str(row[col_map["rate"]] or "") if "rate" in col_map and col_map["rate"] < len(row) else ""
            raw_hsn = " ".join(str(row[col_map["hsn"]] or "").split()) if "hsn" in col_map and col_map["hsn"] < len(row) else ""
            raw_product_code = " ".join(str(row[col_map["product_code"]] or "").split()) if "product_code" in col_map and col_map["product_code"] < len(row) else ""
            amt_m = re.search(r"(\d[\d,]*(?:\.\d{1,2})?)", raw_amt)
            if not amt_m:
                continue
            qty_m = re.search(r"(\d[\d,]*(?:\.\d{1,4})?)\s*([A-Za-z.]{1,10})?", raw_qty)
            rate_m = re.search(r"(\d[\d,]*(?:\.\d{1,4})?)", raw_rate)
            try:
                amount = _template_amount(amt_m.group(1), 1, "Amount", round_extra=True)
                quantity = _template_amount(qty_m.group(1), 1, "Quantity", places=4) if qty_m else Decimal("1")
                rate = _template_amount(rate_m.group(1), 1, "Rate", places=4) if rate_m else (
                    (amount / quantity).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP) if quantity > 0 else amount
                )
            except ValueError:
                continue
            if amount <= 0 or quantity <= 0:
                continue
            unit = (qty_m.group(2) if qty_m and qty_m.group(2) else "Nos").rstrip(".")
            if unit.casefold() in {"pc", "pcs", "piece", "pieces"}:
                unit = "Pcs"
            items.append(InventoryLine(
                stock_item=desc[:255],
                quantity=quantity,
                unit=unit[:16],
                rate=rate,
                amount=amount,
                direction="",
                hsn_code=raw_hsn[:16],
                product_code=raw_product_code[:100],
            ))
        if items:
            return items
    return []


def _extract_generic_text_items(lines: list[str]) -> list[InventoryLine]:
    """Fallback heuristic for numbered item lines (`1 <desc> ... <qty> <rate> <amount>`)."""
    items: list[InventoryLine] = []
    num_re = re.compile(r"\b\d[\d,]*(?:\.\d{1,4})?\b")
    for line in lines:
        if re.match(r"^\s*(?:GRAND\s+TOTAL|Gross\s+Total|Invoice\s+Total|Total|Sub\s*Total)\b", line, re.I):
            continue
        row_m = re.match(r"^\s*(\d{1,3})\s+([A-Za-z].+)$", line)
        if not row_m:
            continue
        body = row_m.group(2).strip()
        num_matches = list(num_re.finditer(body))
        if len(num_matches) < 3:
            continue
        first_num_idx = next((m.start() for m in num_matches if len(m.group(0)) >= 4 or "." in m.group(0)), num_matches[0].start())
        desc = body[:first_num_idx].strip(" -|")
        if not desc or not re.search(r"[A-Za-z]", desc):
            continue
        hsn_match = re.search(r"\b(\d{6,8})\b", body[first_num_idx:])
        hsn_code = hsn_match.group(1) if hsn_match else ""
        vals: list[tuple[Decimal, str]] = []
        for m in num_matches:
            raw = m.group(0)
            if raw == hsn_code:
                continue
            try:
                vals.append((Decimal(raw.replace(",", "")), raw))
            except InvalidOperation:
                continue
        found_triple: tuple[Decimal, Decimal, Decimal] | None = None
        for i, (qty, _) in enumerate(vals):
            if qty <= 0:
                continue
            for j in range(i + 1, len(vals)):
                rate, _ = vals[j]
                if rate <= 0:
                    continue
                for k in range(j + 1, len(vals)):
                    amt, _ = vals[k]
                    if amt > 0 and abs(qty * rate - amt) <= max(Decimal("1.00"), amt * Decimal("0.01")):
                        found_triple = (qty, rate, amt)
                        break
                if found_triple:
                    break
            if found_triple:
                break
        if not found_triple:
            continue
        qty, rate, amt = found_triple
        unit_m = re.search(r"\b(Pcs|PRS|Nos|Box|Boxes|Kgs|Kg|Mts|Mtr|Ltr|Sets?|Doz|Pair|Pairs|Ctn)\b", body, re.I)
        unit = unit_m.group(1) if unit_m else "Nos"
        if unit.casefold() in {"pc", "pcs"}:
            unit = "Pcs"
        items.append(InventoryLine(
            stock_item=" ".join(desc.split())[:255],
            quantity=qty,
            unit=unit,
            rate=rate.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP),
            amount=amt.quantize(CENT, rounding=ROUND_HALF_UP),
            direction="",
            hsn_code=hsn_code,
        ))
    return items


def _parse_pdf_template_group(
    group_pages: list[str],
    mapping: dict[str, str],
    name_hint: str,
    index: int,
    voucher_type: str | None = None,
    tables: list[list[list[str | None]]] | None = None,
) -> Draft:
    lines = [line.strip() for page in group_pages for line in page.splitlines() if line.strip()]

    def value_for(field_name: str, mode: str = "text") -> str:
        return _extract_pdf_template_value(mapping.get(field_name) or "", lines, mode=mode)

    resolved_type = (voucher_type or "").strip() or value_for("type")
    when = _cell_date(value_for("date", mode="date"))
    reference = value_for("number", mode="number") or f"PDF-{name_hint}-{index}"
    narration = value_for("narration") or f"Imported invoice {reference}"
    draft = Draft(
        index=index,
        voucher_type=resolved_type,
        date=when,
        reference=reference[:255],
        narration=narration[:2000],
    )

    is_gst_mode = bool(mapping.get("party_name") or mapping.get("invoice_total"))
    if is_gst_mode:
        for field_name, mode in (("date", "date"), ("party_name", "text"), ("invoice_total", "amount")):
            if mapping.get(field_name) and not value_for(field_name, mode=mode):
                draft.errors.append(
                    f"Could not find a value after the configured PDF label '{mapping.get(field_name, field_name)}'."
                )
        party_name = value_for("party_name")
        is_purchase = resolved_type.casefold() not in {"sales", "credit note"}
        ledger_type = "Sales" if not is_purchase and resolved_type.casefold() == "sales" else (
            resolved_type if resolved_type in _MAIN_LEDGER_CANDIDATES else ("Purchase" if is_purchase else "Sales")
        )
        raw_total = value_for("invoice_total", mode="amount")
        invoice_total: Decimal | None = None
        if raw_total:
            try:
                invoice_total = _template_amount(raw_total, index, "Invoice Total")
                if invoice_total <= 0:
                    raise ValueError(f"Row {index}: Invoice Total must be greater than zero.")
            except ValueError as exc:
                draft.errors.append(str(exc))

        taxes: dict[str, Decimal] = {}
        for tax_key, tax_name in (("igst_amount", "igst"), ("cgst_amount", "cgst"), ("sgst_amount", "sgst")):
            raw_tax = value_for(tax_key, mode="amount")
            if raw_tax:
                try:
                    tax_amt = _template_amount(raw_tax, index, tax_name.upper())
                    if tax_amt:
                        taxes[tax_name] = tax_amt
                except ValueError as exc:
                    draft.errors.append(str(exc))

        round_off = Decimal("0")
        raw_round = value_for("round_off", mode="amount")
        if raw_round:
            try:
                round_off = _parse_signed_template_amount(raw_round, "Round Off")
            except ValueError as exc:
                draft.errors.append(str(exc))

        tax_total = sum(taxes.values(), Decimal("0"))
        taxable_amount: Decimal | None = None
        raw_taxable = value_for("taxable_amount", mode="amount")
        if raw_taxable:
            try:
                taxable_amount = _template_amount(raw_taxable, index, "Taxable Amount")
            except ValueError as exc:
                draft.errors.append(str(exc))
        elif invoice_total is not None:
            computed = invoice_total - tax_total - round_off
            if computed > 0:
                taxable_amount = computed

        if invoice_total is not None and taxable_amount is not None:
            if abs(taxable_amount + tax_total + round_off - invoice_total) > Decimal("0.02"):
                if round_off and abs(taxable_amount + tax_total - round_off - invoice_total) <= Decimal("0.02"):
                    round_off = -round_off
                else:
                    draft.errors.append(
                        f"Invoice totals do not reconcile: taxable {taxable_amount}, tax {tax_total}, "
                        f"round-off {round_off}, invoice total {invoice_total}."
                    )

        if party_name:
            draft.party = party_name[:255]
        if is_purchase:
            draft.supplier_reference = reference[:255]
        if invoice_total is not None:
            draft.invoice_total = invoice_total

        extracted_items, _, _ = _extract_pdf_inventory_items(group_pages)
        if not extracted_items and tables:
            extracted_items = _extract_inventory_from_pdf_tables(tables)
        if not extracted_items:
            merged_lines = [line for page in group_pages for line in _merge_wrapped_invoice_lines(page)]
            extracted_items = _extract_generic_text_items(merged_lines)
        main_candidates = _MAIN_LEDGER_CANDIDATES[ledger_type]
        for item in extracted_items:
            item.direction = "in" if is_purchase else "out"
            item.accounting_ledger_candidates = main_candidates
        draft.inventory = extracted_items

        if taxable_amount and taxable_amount > 0:
            draft.lines.append(Line(
                main_candidates[0],
                taxable_amount,
                is_purchase,
                ledger_candidates=main_candidates,
                is_inventory_accounting=bool(draft.inventory),
            ))
        for tax_name, amount in taxes.items():
            if amount > 0:
                candidates = _tax_candidates(ledger_type, tax_name)
                draft.lines.append(Line(candidates[0], amount, is_purchase, ledger_candidates=candidates))
        if round_off:
            rounding_candidates = ("Round Off", "Rounding Off", "Rounded Off")
            rounding_debit = (round_off < 0 and not is_purchase) or (round_off > 0 and is_purchase)
            draft.lines.append(Line(rounding_candidates[0], abs(round_off), rounding_debit, ledger_candidates=rounding_candidates))
        if party_name and invoice_total is not None and invoice_total > 0:
            draft.lines.append(Line(party_name[:255], invoice_total, not is_purchase, is_party=True))
    else:
        for field_name, mode in (
            ("date", "date"),
            ("debit_ledger", "text"),
            ("debit_amount", "amount"),
            ("credit_ledger", "text"),
            ("credit_amount", "amount"),
        ):
            if not value_for(field_name, mode=mode):
                draft.errors.append(
                    f"Could not find a value after the configured PDF label '{mapping.get(field_name, field_name)}'."
                )
        for ledger_field, amount_field, is_debit in (
            ("debit_ledger", "debit_amount", True),
            ("credit_ledger", "credit_amount", False),
        ):
            ledger, raw_amount = value_for(ledger_field), value_for(amount_field, mode="amount")
            if not ledger or not raw_amount:
                continue
            try:
                amount = _template_amount(raw_amount, index, amount_field.replace("_", " ").title())
                if amount <= 0:
                    raise ValueError(f"Row {index}: {amount_field.replace('_', ' ').title()} must be greater than zero.")
            except ValueError as exc:
                draft.errors.append(str(exc))
                continue
            draft.lines.append(Line(ledger[:255], amount, is_debit=is_debit))
        if draft.lines:
            draft.invoice_total = draft.lines[0].amount

    validate(draft)
    return draft


def parse_invoice_pdf_template_pages(
    pages: list[str],
    mapping: dict[str, str],
    name_hint: str,
    voucher_type: str | None = None,
    page_tables: list[list[list[list[str | None]]]] | None = None,
) -> Parsed:
    """Parse single-page, multi-page, or multi-bill PDF/OCR pages using saved template rules."""
    if not pages or not any(page.strip() for page in pages):
        raise DocumentError(422, "No selectable text was found in the PDF. Scanned PDFs need OCR before import.")
    if len(pages) > MAX_PDF_PAGES:
        raise DocumentError(422, f"The PDF has more than {MAX_PDF_PAGES} pages; split it and try again.")
    if sum(map(len, pages)) > MAX_PDF_TEXT_CHARS:
        raise DocumentError(422, "The PDF contains too much text to import.")

    party_spec = (mapping.get("party_name") or mapping.get("debit_ledger") or "").strip()
    total_spec = (mapping.get("invoice_total") or mapping.get("debit_amount") or mapping.get("credit_amount") or "").strip()
    party_is_literal = party_spec.startswith("=")

    groups: list[dict[str, Any]] = []
    groups_by_key: dict[tuple[date, str], dict[str, Any]] = {}
    last_group: dict[str, Any] | None = None
    for page_idx, page_text in enumerate(pages):
        page_lines = [line.strip() for line in page_text.splitlines() if line.strip()]
        if not page_lines:
            continue
        p_tables = page_tables[page_idx] if page_tables and page_idx < len(page_tables) else []
        p_num = _extract_pdf_template_value(mapping.get("number") or "", page_lines, mode="number")
        p_date = _cell_date(_extract_pdf_template_value(mapping.get("date") or "", page_lines, mode="date"))
        p_party = "" if party_is_literal else _extract_pdf_template_value(party_spec, page_lines, mode="text")
        p_has_total = bool(_extract_pdf_template_value(total_spec, page_lines, mode="amount"))

        key = (p_date, p_num.casefold()) if (p_date is not None and p_num) else None
        if key is not None and key in groups_by_key:
            target = groups_by_key[key]
            target["pages"].append(page_text)
            target["tables"].extend(p_tables)
            if p_has_total:
                target["has_total"] = True
            last_group = target
            continue

        start_new = False
        if last_group is None:
            start_new = True
        elif key is not None:
            start_new = True
        else:
            if p_num and last_group["number"] and p_num.casefold() != last_group["number"].casefold():
                start_new = True
            elif p_date is not None and last_group["date"] is not None and p_date != last_group["date"]:
                start_new = True
            elif last_group["has_total"] and (p_num or p_date is not None or p_party or p_has_total):
                start_new = True

        if start_new:
            created = {
                "pages": [page_text],
                "tables": list(p_tables),
                "number": p_num,
                "date": p_date,
                "has_total": p_has_total,
            }
            groups.append(created)
            if key is not None:
                groups_by_key[key] = created
            last_group = created
        else:
            assert last_group is not None
            last_group["pages"].append(page_text)
            last_group["tables"].extend(p_tables)
            if not last_group["number"] and p_num:
                last_group["number"] = p_num
            if last_group["date"] is None and p_date is not None:
                last_group["date"] = p_date
            if p_has_total:
                last_group["has_total"] = True
            if last_group["date"] is not None and last_group["number"]:
                groups_by_key.setdefault((last_group["date"], last_group["number"].casefold()), last_group)

    if len(groups) > MAX_VOUCHERS:
        raise DocumentError(422, f"The PDF has more than {MAX_VOUCHERS} invoices; split the file.")

    vouchers = [
        _parse_pdf_template_group(
            group["pages"],
            mapping,
            name_hint,
            index,
            voucher_type=voucher_type,
            tables=group["tables"] or None,
        )
        for index, group in enumerate(groups, start=1)
    ]
    return Parsed(
        vouchers=vouchers,
        warnings=["PDF text fields were read using your saved labels. Verify the values and balanced voucher lines before posting."],
    )


def parse_invoice_pdf_template_text(
    text: str,
    mapping: dict[str, str],
    name_hint: str,
    voucher_type: str | None = None,
    tables: list[list[list[str | None]]] | None = None,
) -> Parsed:
    """Parse selectable or OCR-recognized invoice text using user-supplied labels or extraction rules."""
    pages = text.split("\f") if "\f" in text else [text]
    return parse_invoice_pdf_template_pages(
        pages,
        mapping,
        name_hint,
        voucher_type=voucher_type,
        page_tables=[tables] if tables else None,
    )
