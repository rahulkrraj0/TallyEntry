import re
import xml.etree.ElementTree as ET
from decimal import Decimal, InvalidOperation

from pydantic import ValidationError

from app.domains.gst.schemas import (
    GSTDemoCompany,
    GSTDemoDocument,
    GSTDemoItem,
    GSTDemoItemDefault,
    GSTDemoLedgerEntry,
    GSTDemoParty,
    GSTDemoTax,
    GSTDemoVoucher,
)

ROOT = "TallyEntryGSTDemo"


class GSTDemoXMLError(ValueError):
    pass


def _decimal(value: str | None, field: str) -> Decimal:
    try:
        return Decimal((value or "").strip())
    except InvalidOperation as exc:
        raise GSTDemoXMLError(f"{field} must be a decimal number") from exc


def _required(parent: ET.Element, tag: str) -> ET.Element:
    node = parent.find(tag)
    if node is None:
        raise GSTDemoXMLError(f"Missing XML element: {tag}")
    return node


def _text(parent: ET.Element, tag: str) -> str:
    value = (_required(parent, tag).text or "").strip()
    if not value:
        raise GSTDemoXMLError(f"XML element {tag} cannot be blank")
    return value


def _party(node: ET.Element) -> GSTDemoParty:
    state = _required(node, "State")
    return GSTDemoParty(
        ledger_name=_text(node, "LedgerName"),
        gstin=(node.findtext("GSTIN") or "").strip() or None,
        state=(state.text or "").strip(),
        state_code=state.get("code", ""),
    )


def parse_demo_xml(source: str) -> GSTDemoDocument:
    if re.search(r"<!\s*(DOCTYPE|ENTITY)\b", source, re.IGNORECASE):
        raise GSTDemoXMLError("DOCTYPE and entity declarations are not allowed")
    try:
        root = ET.fromstring(source)
    except ET.ParseError as exc:
        raise GSTDemoXMLError(f"Malformed XML: {exc}") from exc
    if root.tag != ROOT or root.get("format") != "illustrative-only":
        raise GSTDemoXMLError(f"Expected {ROOT} demo XML with format='illustrative-only'")

    company_node = _required(root, "Company")
    state = _required(company_node, "State")
    company = GSTDemoCompany(
        name=_text(company_node, "Name"),
        gstin=_text(company_node, "GSTIN"),
        state=(state.text or "").strip(),
        state_code=state.get("code", ""),
        registration_type=_text(company_node, "RegistrationType"),
    )

    defaults = []
    default_values: dict[str, GSTDemoItemDefault] = {}
    defaults_node = root.find("StockItemDefaults")
    if defaults_node is not None:
        for node in defaults_node.findall("StockItem"):
            item_default = GSTDemoItemDefault(
                stock_item=node.get("name", ""),
                hsn=node.get("hsn", ""),
                gst_rate=_decimal(node.get("gst_rate"), "Default GST rate"),
            )
            key = item_default.stock_item.casefold()
            if key in default_values:
                raise GSTDemoXMLError(f"Duplicate stock item defaults for {item_default.stock_item}")
            defaults.append(item_default)
            default_values[key] = item_default

    vouchers = []
    for node in _required(root, "Vouchers").findall("Voucher"):
        place = _required(node, "PlaceOfSupply")
        items = []
        for item in _required(node, "Items").findall("Item"):
            quantity = _required(item, "Quantity")
            item_name = _text(item, "StockItem")
            item_default = default_values.get(item_name.casefold())
            hsn = (item.findtext("HSN") or "").strip() or (item_default.hsn if item_default else "")
            gst_rate_text = (item.findtext("GSTRate") or "").strip()
            gst_rate = _decimal(gst_rate_text, "GSTRate") if gst_rate_text else item_default.gst_rate if item_default else Decimal("-1")
            items.append(
                GSTDemoItem(
                    stock_item=item_name,
                    quantity=_decimal(quantity.text, "Quantity"),
                    unit=quantity.get("unit", ""),
                    rate=_decimal(item.findtext("Rate"), "Rate"),
                    hsn=hsn,
                    taxable_value=_decimal(item.findtext("TaxableValue"), "TaxableValue"),
                    gst_rate=gst_rate,
                )
            )
        taxes = [
            GSTDemoTax(component=tax.get("component", ""), rate=_decimal(tax.get("rate"), "Tax rate"), amount=_decimal(tax.text, "Tax amount"))
            for tax in _required(node, "TaxBreakdown").findall("Tax")
        ]
        entries = [
            GSTDemoLedgerEntry(ledger=entry.get("ledger", ""), side=entry.get("side", ""), amount=_decimal(entry.text, "Ledger amount"))
            for entry in _required(node, "LedgerEntries").findall("Entry")
        ]
        vouchers.append(
            GSTDemoVoucher(
                voucher_type=_text(node, "VoucherType"),
                shortcut=_text(node, "Shortcut"),
                date=_text(node, "Date"),
                invoice_number=_text(node, "InvoiceNumber"),
                supplier_invoice_number=(node.findtext("SupplierInvoiceNumber") or "").strip() or None,
                party=_party(_required(node, "Party")),
                place_of_supply=GSTDemoParty(
                    ledger_name="Place of Supply",
                    state=(place.text or "").strip(),
                    state_code=place.get("code", ""),
                ),
                items=items,
                tax_breakdown=taxes,
                ledger_entries=entries,
                taxable_value=_decimal(node.findtext("TaxableValue"), "Voucher taxable value"),
                invoice_total=_decimal(node.findtext("InvoiceTotal"), "Invoice total"),
            )
        )
    try:
        return GSTDemoDocument(company=company, stock_item_defaults=defaults, vouchers=vouchers)
    except ValidationError as exc:
        raise GSTDemoXMLError("; ".join(error["msg"] for error in exc.errors())) from exc


def _add(parent: ET.Element, tag: str, text: str | None = None, **attributes: str) -> ET.Element:
    node = ET.SubElement(parent, tag, attributes)
    if text is not None:
        node.text = text
    return node


def export_demo_xml(document: GSTDemoDocument) -> str:
    root = ET.Element(ROOT, {"format": "illustrative-only", "version": "1"})
    company = _add(root, "Company")
    _add(company, "Name", document.company.name)
    _add(company, "GSTIN", document.company.gstin)
    _add(company, "State", document.company.state, code=document.company.state_code)
    _add(company, "RegistrationType", document.company.registration_type)
    defaults = _add(root, "StockItemDefaults")
    for item in document.stock_item_defaults:
        _add(defaults, "StockItem", name=item.stock_item, hsn=item.hsn, gst_rate=f"{item.gst_rate:.2f}")
    vouchers = _add(root, "Vouchers")
    for voucher in document.vouchers:
        node = _add(vouchers, "Voucher")
        for key, value in (
            ("VoucherType", voucher.voucher_type),
            ("Shortcut", voucher.shortcut),
            ("Date", voucher.date.isoformat()),
            ("InvoiceNumber", voucher.invoice_number),
        ):
            _add(node, key, value)
        if voucher.supplier_invoice_number:
            _add(node, "SupplierInvoiceNumber", voucher.supplier_invoice_number)
        party = _add(node, "Party")
        _add(party, "LedgerName", voucher.party.ledger_name)
        if voucher.party.gstin:
            _add(party, "GSTIN", voucher.party.gstin)
        _add(party, "State", voucher.party.state, code=voucher.party.state_code)
        _add(node, "PlaceOfSupply", voucher.place_of_supply.state, code=voucher.place_of_supply.state_code)
        items = _add(node, "Items")
        for item in voucher.items:
            item_node = _add(items, "Item")
            _add(item_node, "StockItem", item.stock_item)
            _add(item_node, "Quantity", str(item.quantity), unit=item.unit)
            _add(item_node, "Rate", f"{item.rate:.2f}")
            _add(item_node, "HSN", item.hsn)
            _add(item_node, "TaxableValue", f"{item.taxable_value:.2f}")
            _add(item_node, "GSTRate", f"{item.gst_rate:.2f}")
        breakdown = _add(node, "TaxBreakdown")
        for tax in voucher.tax_breakdown:
            _add(breakdown, "Tax", f"{tax.amount:.2f}", component=tax.component, rate=f"{tax.rate:.2f}")
        entries = _add(node, "LedgerEntries")
        for entry in voucher.ledger_entries:
            _add(entries, "Entry", f"{entry.amount:.2f}", ledger=entry.ledger, side=entry.side)
        _add(node, "TaxableValue", f"{voucher.taxable_value:.2f}")
        _add(node, "InvoiceTotal", f"{voucher.invoice_total:.2f}")
    return '<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(root, encoding="unicode")
