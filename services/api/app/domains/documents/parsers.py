"""Turn uploaded Tally XML, Excel, CSV, or text-based PDF invoices into voucher DRAFTS with validation errors.

Nothing here talks to Tally. A draft with errors is shown to the user and never posted; a draft without errors can be posted
through the normal voucher job path. Anything the Bridge cannot post faithfully (stock lines, cancel/delete actions) is an ERROR,
never silently dropped, so a half-imported voucher can not slip through.
"""

import csv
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


@dataclass
class Line:
    ledger: str
    amount: Decimal
    is_debit: bool
    is_party: bool = False
    bill_ref: str | None = None
    ledger_candidates: tuple[str, ...] | None = None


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
_DATE_FORMATS = ("%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y", "%d-%b-%Y", "%d-%b-%y", "%d %b %Y", "%d.%m.%Y", "%Y%m%d")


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


def _read_rows(data: bytes, filename: str) -> list[list[Any]]:
    if filename.lower().endswith(".csv"):
        text = data.decode("utf-8-sig", errors="replace")
        try:
            dialect = csv.Sniffer().sniff(text[:4096], delimiters=",;\t")
        except csv.Error:
            dialect = csv.excel
        return [list(r) for r in csv.reader(io.StringIO(text), dialect)]
    try:
        from openpyxl import load_workbook
    except ImportError:
        raise DocumentError(503, "Excel import needs the 'openpyxl' package on the server.")
    try:
        wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
        try:
            ws = wb.worksheets[0]
            return [list(r) for r in ws.iter_rows(values_only=True)]
        finally:
            wb.close()
    except Exception:
        raise DocumentError(422, "The workbook could not be read. Save it as .xlsx (not .xls) and try again.")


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


def _template_type(filename: str, rows: list[list[Any]], header: list[Any]) -> str:
    text = " ".join(str(value or "") for row in rows[:2] for value in row).casefold()
    filename = filename.casefold()
    header_text = " ".join(str(value or "") for value in header).casefold()
    if "credit note number" in header_text:
        return "Credit Note"
    if "debit note number" in header_text:
        return "Debit Note"
    if "purchase data" in text or "purchase_excel" in filename:
        return "Purchase"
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
    rows: list[list[Any]], header_at: int, filename: str, name_hint: str,
) -> Parsed:
    header = rows[header_at]
    columns = _vouchrit_columns(header)
    missing = [field for field in ("party", "number", "date") if field not in columns]
    if missing:
        raise DocumentError(422, f"The invoice template is missing required column(s): {', '.join(missing)}.")
    voucher_type = _template_type(filename, rows, header)
    itemized = "stock_item" in columns
    if "taxable" not in columns:
        raise DocumentError(422, "The invoice template has no Taxable Amount column.")

    out = Parsed(vouchers=[])
    current: Draft | None = None
    current_key: tuple[Any, ...] | None = None
    totals: dict[str, Decimal] = {}
    explicit_totals: dict[str, Decimal] = {}
    has_template_metadata = any(field in columns for field in ("gstin", "place", "hsn", "gst_rate", "additional_description"))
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
                    current.lines.append(Line(explicit, amount, main_is_debit))
            if main_amount:
                current.lines.append(Line(main_candidates[0], main_amount, main_is_debit, ledger_candidates=main_candidates))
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
                        gst_rate=gst_rate,
                        additional_description=str(get("additional_description") or "").strip(),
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
        unit_hint = ""
        for unit_row in rows[header_at + 1:min(next_header, header_at + 8)]:
            candidate = text(cell(unit_row, 7))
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

        last_draft: Draft | None = None
        for row_number in range(header_at + 1, next_header):
            row = rows[row_number]
            if not any(text(value) for value in row):
                last_draft = None
                continue
            number = text(cell(row, 3))
            when = _cell_date(cell(row, 4))
            taxable = cell(row, 8)
            try:
                taxable_value = _template_amount(taxable, row_number + 1, "Taxable", round_extra=False)
            except (ValueError, InvalidOperation):
                last_draft = None
                continue
            # The printed form has several header rows after the detected column labels.
            if taxable_value <= 0:
                last_draft = None
                continue

            row_party = text(cell(row, 0)) if voucher_type == "Purchase" else (sales_party_ledger or "").strip()
            row_place_of_supply = text(cell(row, 0)) if voucher_type == "Sales" else ""
            has_item_details = any(text(cell(row, column)) for column in (5, 6, 7))
            if not number and when is None and not text(cell(row, 0)) and not has_item_details:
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
                gstin=(text(cell(row, 2)) or (last_draft.gstin if continuation and last_draft else "")) if voucher_type == "Purchase" else "",
                place_of_supply=row_place_of_supply,
                source_company_name=owner_name,
                source_company_gstin=owner_gstin,
                requires_party_ledger=voucher_type == "Sales" and not bool((sales_party_ledger or "").strip()),
            )
            if not number and not continuation:
                draft.errors.append(f"Row {row_number + 1}: invoice number is missing.")
            if when is None:
                draft.errors.append(f"Row {row_number + 1}: invoice date is missing or not understood.")
            if voucher_type == "Purchase" and not draft.party:
                draft.errors.append(f"Row {row_number + 1}: supplier name is missing.")
            if voucher_type == "Sales" and not draft.party:
                draft.errors.append("Select a Tally party ledger for B2C sales before checking or posting.")

            fields = (("taxable", 8), ("igst", 9), ("cgst", 10), ("sgst", 11))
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
            reported_total = cell(row, 12)
            if reported_total not in (None, ""):
                try:
                    total_from_sheet = _template_amount(reported_total, row_number + 1, "Invoice total", round_extra=True)
                    combined_tax = sum(
                        (_template_amount(cell(row, column), row_number + 1, field_name.title(), round_extra=True)
                         for field_name, column in (("IGST", 9), ("CGST", 10), ("SGST", 11))),
                        Decimal("0"),
                    )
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
            total = taxable_amount + sum(taxes.values(), Decimal("0"))

            is_purchase = voucher_type == "Purchase"
            stock_item = text(cell(row, 5))
            if stock_item:
                try:
                    quantity = _template_amount(cell(row, 7), row_number + 1, "Quantity", places=4)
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
                        hsn_code=text(cell(row, 6)),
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
                    draft.lines.append(Line(candidates[0], amount, debit, ledger_candidates=candidates))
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
            else:
                out.vouchers.append(draft)
                last_draft = draft
            if len(out.vouchers) > MAX_VOUCHERS:
                raise DocumentError(422, f"The sheet has more than {MAX_VOUCHERS} vouchers; split the file.")

        for draft in out.vouchers:
            validate(draft)

    out.warnings.append("Contiguous rows with the same invoice number and date, plus blank invoice continuation rows, are grouped into one voucher. Rows with different invoice numbers remain separate.")
    if any(draft.inventory for draft in out.vouchers):
        out.warnings.append("Product descriptions were detected and imported as inventory lines; item rates are calculated from taxable value divided by quantity.")
    else:
        out.warnings.append("Tax invoice form detected. Stock-item descriptions are not present in the sheet, so these are imported as accounting vouchers without inventory lines.")
    if any(v.voucher_type == "Sales" for v in out.vouchers) and not (sales_party_ledger or "").strip():
        out.warnings.append("B2C sales rows do not name a customer; select the appropriate Tally party ledger before posting.")
    return out


def parse_sheet(
    data: bytes,
    filename: str,
    default_type: str | None,
    name_hint: str,
    sales_party_ledger: str | None = None,
    column_mapping: dict[str, str] | None = None,
) -> Parsed:
    rows = _read_rows(data, filename)
    if len(rows) > MAX_ROWS:
        raise DocumentError(422, f"The sheet has {len(rows)} rows; at most {MAX_ROWS} can be imported at once.")
    if column_mapping is None:
        tax_invoice = _parse_tax_invoice_workbook(rows, name_hint, sales_party_ledger)
        if tax_invoice is not None:
            return tax_invoice
        header_at = next((i for i, row in enumerate(rows[:30]) if _vouchrit_columns(row).get("party") is not None), None)
        if header_at is not None:
            return _parse_vouchrit_template(rows, header_at, filename, name_hint)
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
    if "type" not in col and not default_type:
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
_PDF_GSTIN = re.compile(r"\b\d{2}[A-Z]{5}\d{4}[A-Z][A-Z0-9]Z[A-Z0-9]\b", re.I)
_PDF_ITEM = re.compile(
    rf"^\s*(?P<number>\d{{1,4}})\.\s+(?P<description>.+?)\s+"
    rf"(?P<hsn>[A-Z0-9-]{{4,12}})\s+(?P<quantity>{_PDF_NUMBER})\s+"
    rf"(?P<unit>[A-Z][A-Z.]{{0,15}})\s+(?P<list_price>{_PDF_MONEY})\s+"
    rf"(?P<discount>{_PDF_NUMBER})\s*%\s+(?P<price>{_PDF_MONEY})\s+"
    rf"(?P<amount>{_PDF_MONEY})\s*$",
    re.IGNORECASE,
)
_PDF_TALLY_ITEM = re.compile(
    rf"^\s*(?P<number>\d{{1,4}})\s+(?P<description>.+?)\s+"
    rf"(?P<hsn>[A-Z0-9-]{{4,12}})\s+(?P<quantity>{_PDF_NUMBER})\s+"
    rf"(?P<unit>[A-Z][A-Z.]{{0,15}})\s+(?P<price>{_PDF_MONEY})\s+"
    rf"[A-Z][A-Z.]{{0,15}}\s+(?P<amount>{_PDF_MONEY})\s*$",
    re.IGNORECASE,
)
_PDF_TALLY_ITEM_LIST_PRICE = re.compile(
    rf"^\s*(?P<number>\d{{1,4}})\s+(?P<description>.+?)\s+"
    rf"(?P<hsn>[A-Z0-9-]{{4,12}})\s+(?P<quantity>{_PDF_NUMBER})\s+"
    rf"(?P<unit>[A-Z][A-Z.]{{0,15}})\s+(?P<list_price>{_PDF_MONEY})\s+"
    rf"(?P<price>{_PDF_MONEY})\s+[A-Z][A-Z.]{{0,15}}\s+(?P<amount>{_PDF_MONEY})\s*$",
    re.IGNORECASE,
)
_PDF_TALLY_ITEM_NO_HSN = re.compile(
    rf"^\s*(?P<number>\d{{1,4}})\s+(?P<description>.+?)\s+"
    rf"(?P<quantity>{_PDF_NUMBER})\s+(?P<unit>[A-Z][A-Z.]{{0,15}})\s+"
    rf"(?P<price>{_PDF_MONEY})\s+[A-Z][A-Z.]{{0,15}}\s+(?P<amount>{_PDF_MONEY})\s*$",
    re.IGNORECASE,
)


def _pdf_first_column(value: str) -> str:
    return re.split(r"\s{2,}", value.strip(), maxsplit=1)[0].strip()


def _pdf_header(text: str) -> dict[str, Any] | None:
    lines = text.splitlines()
    invoice_marker = next((index for index, line in enumerate(lines) if re.search(r"\b(?:TAX\s+)?INVOICE\b", line, re.I)), None)
    if invoice_marker is None:
        return None

    invoice_number = ""
    invoice_date: date | None = None
    seller_name = ""
    buyer_name = ""
    seller_gstin = ""
    buyer_gstin = ""
    place_of_supply = ""
    invoice_match = re.search(r"\bInvoice\s*(?:No\.?|Number|#)\s*[:.\-]*\s*([A-Z0-9][A-Z0-9/-]*)", text, re.I)
    if invoice_match and invoice_match.group(1).casefold() not in {"dated", "date", "e-way", "bill"}:
        invoice_number = invoice_match.group(1).strip()
    date_match = re.search(
        r"\b(?:Dated|Invoice\s+Date)\s*[:.\-]*\s*(\d{1,2}[-/ ](?:\d{1,2}|[A-Za-z]{3,9})[-/ ]\d{2,4})",
        text,
        re.I,
    )
    if date_match:
        invoice_date = _cell_date(date_match.group(1))
    if not invoice_number or invoice_date is None:
        for index, line in enumerate(lines):
            if not re.search(r"\bInvoice\s*(?:No\.?|Number|#)\b", line, re.I) or not re.search(r"\b(?:Dated|Invoice\s+Date)\b", line, re.I):
                continue
            for value_line in lines[index + 1:index + 5]:
                dated_value = re.search(
                    r"\b(?P<number>[A-Z0-9][A-Z0-9/-]*)\s+(?P<date>\d{1,2}[-/](?:\d{1,2}|[A-Za-z]{3,9})[-/]\d{2,4})\b",
                    value_line,
                    re.I,
                )
                if dated_value:
                    if not invoice_number or invoice_number.casefold() in {"e-way", "bill"}:
                        invoice_number = dated_value.group("number")
                    if invoice_date is None:
                        invoice_date = _cell_date(dated_value.group("date"))
                    if invoice_number and invoice_date:
                        break
                cells = [cell.strip() for cell in re.split(r"\s{2,}", value_line.strip()) if cell.strip()]
                date_index = next((i for i, cell in enumerate(cells) if _cell_date(cell) is not None), None)
                if date_index is None:
                    continue
                if invoice_date is None:
                    invoice_date = _cell_date(cells[date_index])
                if not invoice_number and date_index:
                    invoice_number = cells[date_index - 1]
                break
            if invoice_number and invoice_date:
                break

    gstins = list(dict.fromkeys(match.upper() for match in _PDF_GSTIN.findall(text)))
    if gstins:
        seller_gstin = gstins[0]
    if len(gstins) > 1:
        buyer_gstin = gstins[1]

    legal_names: list[str] = []
    for line in lines:
        legal_names.extend(
            " ".join(match.group(1).split())
            for match in re.finditer(r"\bLegal\s+Name\s*:\s*(.+?)(?=\s{2,}|$)", line, re.I)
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

    for index, line in enumerate(lines):
        if not re.search(r"\bBilled\s+to\s*:|\bBuyer\s*\(\s*Bill\s+to\s*\)", line, re.I):
            continue
        first_column = _pdf_first_column(line)
        inline_match = re.search(r"\bBilled\s+to\s*:\s*(.*)$", first_column, re.I)
        buyer_name = (inline_match.group(1).strip() if inline_match else "")
        party_lines = lines[index + 1:min(index + 12, len(lines))]
        if not buyer_name:
            buyer_name = next(
                (
                    candidate for party_line in party_lines
                    if (candidate := _pdf_first_column(party_line))
                    and not re.search(r"\b(?:GSTIN|State Name|Code|Place of Supply)\b", candidate, re.I)
                ),
                "",
            )
        for party_line in party_lines:
            gstin_match = re.search(r"\bGSTIN\s*/\s*UIN\s*:\s*([A-Z0-9]{15})\b", party_line, re.I)
            if gstin_match and not buyer_gstin:
                buyer_gstin = gstin_match.group(1).upper()
                break
        break
    for line in lines:
        place_match = re.search(r"\bPlace\s+of\s+Supply\s*:\s*(.+)$", line, re.I)
        if place_match:
            candidate = _pdf_first_column(place_match.group(1))
            if candidate and not re.search(r"\bBill\s+To\b", candidate, re.I):
                place_of_supply = candidate
                break
    if not seller_name and invoice_marker + 1 < len(lines):
        first_gstin_index = next(
            (i for i, line in enumerate(lines) if _PDF_GSTIN.search(line)),
            len(lines),
        )
        seller_search_end = first_gstin_index if first_gstin_index > invoice_marker else min(len(lines), invoice_marker + 12)
        seller_parts: list[str] = []
        for line in lines[invoice_marker + 1:seller_search_end]:
            cells = [cell.strip() for cell in re.split(r"\s{2,}", line.strip()) if cell.strip()]
            candidate = cells[0] if cells else ""
            if len(cells) > 1 and all(cell == cell.upper() and not re.search(r"\d", cell) for cell in cells):
                candidate = " ".join(cells)
            if (
                candidate
                and candidate == candidate.upper()
                and not re.search(r"\d", candidate)
                and not re.search(
                    r"\b(?:ORIGINAL|INVOICE|DATED|TRANSPORT|PLACE OF SUPPLY|GSTIN|PAN|IRN|E-WAY|DELIVERY NOTE|MODE/TERMS|ACK|DOCUMENT TYPE|SUPPLY TYPE)\b",
                    candidate,
                    re.I,
                )
            ):
                seller_parts.append(candidate)
            elif seller_parts:
                break
        seller_name = " ".join(seller_parts[:2])
    return {
        "number": invoice_number,
        "date": invoice_date,
        "seller_name": seller_name,
        "seller_gstin": seller_gstin,
        "buyer_name": buyer_name,
        "buyer_gstin": buyer_gstin,
        "place_of_supply": place_of_supply,
    }


def _pdf_amount(value: str) -> Decimal:
    return Decimal(value.replace(",", "")).quantize(CENT, rounding=ROUND_HALF_UP)


def _pdf_summary(pages: list[str]) -> tuple[Decimal, dict[str, Decimal], Decimal | None, Decimal | None, Decimal | None]:
    discount = Decimal("0")
    taxes: dict[str, Decimal] = {}
    printed_rounding: Decimal | None = None
    grand_total: Decimal | None = None
    grand_quantity: Decimal | None = None
    for line in "\n".join(pages).splitlines():
        amount_match = re.search(rf"({_PDF_MONEY})\s*$", line)
        if not amount_match:
            continue
        amount = _pdf_amount(amount_match.group(1))
        discount_match = re.search(r"\b(?:Less|Add)\s*:\s*Discount\b", line, re.I)
        if discount_match:
            discount += amount
            continue
        tax_match = re.search(r"\b(?:Less|Add)\s*:\s*(IGST|CGST|SGST|CESS|VAT|TCS)\b", line, re.I)
        if tax_match:
            tax_name = tax_match.group(1).casefold()
            taxes[tax_name] = taxes.get(tax_name, Decimal("0")) + amount
            continue
        round_match = re.search(r"\b(Add|Less)\s*:\s*Rounded\s*Off\b.*?(\(-\)|\(\+\))?", line, re.I)
        if not round_match:
            round_match = re.search(r"\bRO\s+(\(?-?\)?\s*" + _PDF_MONEY + r")\s*$", line, re.I)
        if round_match:
            negative = (
                round_match.lastindex is not None
                and round_match.lastindex >= 1
                and (
                    round_match.group(1).casefold() == "less"
                    or (round_match.lastindex >= 2 and round_match.group(2) == "(-)")
                )
            ) or (round_match.lastindex == 1 and "-" in round_match.group(1))
            printed_rounding = -amount if negative else amount
            continue
        total_match = re.search(r"\bGrand\s+Total\b", line, re.I)
        if total_match:
            grand_total = amount
            quantity_match = re.search(rf"\bGrand\s+Total\s+({_PDF_NUMBER})\s+[A-Z][A-Z.]*", line, re.I)
            if quantity_match:
                grand_quantity = Decimal(quantity_match.group(1).replace(",", ""))
            continue
        invoice_total_match = re.search(r"\bTotal\s+Invoice\s+(?:Amount|Value\s*\(\s*in\s+figures\s*\))\s*[:.]?\s*(?:Rs\.?\s*)?(?:₹\s*)?([-\d,]+(?:\.\d{1,3})?)\s*$", line, re.I)
        if invoice_total_match:
            grand_total = _pdf_amount(invoice_total_match.group(1).lstrip("-"))
            continue
        simple_tax_match = re.match(r"\s*(IGST|CGST|SGST|CESS|VAT|TCS)\s+", line, re.I)
        if simple_tax_match:
            tax_name = simple_tax_match.group(1).casefold()
            taxes[tax_name] = taxes.get(tax_name, Decimal("0")) + amount
            continue
        tally_total_match = re.match(
            rf"\s*Total\s+({_PDF_NUMBER})\s+[A-Z][A-Z.]*\s+(?:Rs\.?\s*)?(?:₹\s*)?{_PDF_MONEY}\s*$",
            line,
            re.I,
        )
        if tally_total_match:
            grand_total = amount
            grand_quantity = Decimal(tally_total_match.group(1).replace(",", ""))
    return discount, taxes, printed_rounding, grand_total, grand_quantity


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
    for page_index, page_text in enumerate(pages):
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
        inventory: list[InventoryLine] = []
        item_numbers: list[int] = []
        errors: list[str] = []
        for page_number, page_text in enumerate(group_pages, start=1):
            for line in page_text.splitlines():
                match = (
                    _PDF_ITEM.match(line)
                    or _PDF_TALLY_ITEM_LIST_PRICE.match(line)
                    or _PDF_TALLY_ITEM.match(line)
                    or _PDF_TALLY_ITEM_NO_HSN.match(line)
                )
                if not match:
                    continue
                try:
                    quantity = _template_amount(match.group("quantity"), page_number, "Quantity", places=4)
                    price = _template_amount(match.group("price"), page_number, "Price", places=4)
                    amount = _template_amount(match.group("amount"), page_number, "Amount", round_extra=True)
                except (ValueError, InvalidOperation) as exc:
                    errors.append(str(exc) if isinstance(exc, ValueError) else f"Page {page_number}: an item amount is not a number.")
                    continue
                unit = match.group("unit").rstrip(".")
                if unit.casefold() in {"pc", "pcs", "piece", "pieces"}:
                    unit = "Pcs"
                item_numbers.append(int(match.group("number")))
                inventory.append(InventoryLine(
                    stock_item=" ".join(match.group("description").split()),
                    quantity=quantity,
                    unit=unit,
                    rate=price,
                    amount=amount,
                    direction="",
                    hsn_code=match.groupdict().get("hsn") or "",
                ))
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
        discount, taxes, printed_rounding, grand_total, grand_quantity = _pdf_summary(group_pages)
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
            invoice_total=grand_total,
            inventory=inventory,
            errors=errors,
        )
        if gross:
            draft.lines.append(Line(_MAIN_LEDGER_CANDIDATES[selected_type][0], gross, is_purchase,
                                    ledger_candidates=_MAIN_LEDGER_CANDIDATES[selected_type]))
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

    out.warnings.append("Text-based PDF invoices are grouped across pages by invoice number, date, supplier, and customer. Each numbered item row is kept separate.")
    out.warnings.append("Invoice-level discount, GST, and round-off are shown as separate accounting lines; review Tally ledger mappings and totals before posting.")
    out.warnings.append("Scanned/image-only PDFs are not supported; OCR is not performed.")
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
    data: bytes, mapping: dict[str, str], name_hint: str
) -> Parsed:
    """Parse one selectable-text PDF invoice using user-supplied literal field labels."""
    try:
        import pdfplumber
    except ImportError as exc:
        raise DocumentError(503, "PDF invoice import needs the 'pdfplumber' package on the server.") from exc
    try:
        with pdfplumber.open(io.BytesIO(data)) as pdf:
            if len(pdf.pages) > MAX_PDF_PAGES:
                raise DocumentError(422, f"The PDF has more than {MAX_PDF_PAGES} pages; split it and try again.")
            text = "\n".join(page.extract_text() or "" for page in pdf.pages)
    except DocumentError:
        raise
    except Exception as exc:
        logger.exception("Could not read a custom-mapped invoice PDF")
        raise DocumentError(422, "The PDF could not be read. Check that it is not damaged or password-protected.") from exc
    if len(text) > MAX_PDF_TEXT_CHARS:
        raise DocumentError(422, "The PDF contains too much text to import.")
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    if not lines:
        raise DocumentError(422, "No selectable text was found in the PDF. Scanned PDFs need OCR before import.")

    def value_for(field_name: str) -> str:
        label = (mapping.get(field_name) or "").strip().rstrip(":#- ")
        if not label:
            return ""
        pattern = re.compile(rf"^\s*{re.escape(label)}(?:\s*[:#-]\s*|\s+)(.*?)\s*$", re.IGNORECASE)
        for line in lines:
            match = pattern.match(line)
            if match and match.group(1).strip():
                return match.group(1).strip()
        return ""

    index = 1
    voucher_type = value_for("type")
    when = _cell_date(value_for("date"))
    reference = value_for("number") or f"PDF-{name_hint}-{index}"
    narration = value_for("narration") or f"Imported invoice {reference}"
    draft = Draft(
        index=index,
        voucher_type=voucher_type,
        date=when,
        reference=reference[:255],
        narration=narration[:2000],
    )
    required = ("date", "type", "debit_ledger", "debit_amount", "credit_ledger", "credit_amount")
    for field_name in required:
        if not value_for(field_name):
            draft.errors.append(
                f"Could not find a value after the configured PDF label '{mapping.get(field_name, field_name)}'."
            )
    for ledger_field, amount_field, is_debit in (
        ("debit_ledger", "debit_amount", True),
        ("credit_ledger", "credit_amount", False),
    ):
        ledger, raw_amount = value_for(ledger_field), value_for(amount_field)
        if not ledger or not raw_amount:
            continue
        try:
            raw_amount = raw_amount.replace("₹", "").replace("Rs.", "").replace("Rs", "").strip()
            amount = _template_amount(raw_amount, 1, amount_field.replace("_", " ").title())
            if amount <= 0:
                raise ValueError(f"Row 1: {amount_field.replace('_', ' ').title()} must be greater than zero.")
        except ValueError as exc:
            draft.errors.append(str(exc))
            continue
        draft.lines.append(Line(ledger=ledger[:255], amount=amount, is_debit=is_debit))
    if draft.lines:
        draft.invoice_total = draft.lines[0].amount
    validate(draft)
    return Parsed(
        vouchers=[draft],
        warnings=["PDF text fields were read using your saved labels. Verify the values and balanced voucher lines before posting."],
    )
