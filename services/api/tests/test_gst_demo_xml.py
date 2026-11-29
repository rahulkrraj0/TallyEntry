from pathlib import Path

import pytest

from app.domains.gst.schemas import GSTDemoDocument
from app.domains.gst.xml import GSTDemoXMLError, export_demo_xml, parse_demo_xml

SAMPLE = Path(__file__).parents[3] / "GST-DEMO-VOUCHERS.xml"
SAMPLE_TEXT = SAMPLE.read_text(encoding="utf-8")


def test_demo_xml_has_multiple_balanced_sales_and_purchase_vouchers():
    document = parse_demo_xml(SAMPLE_TEXT)
    assert len(document.vouchers) == 3
    assert [voucher.voucher_type for voucher in document.vouchers] == ["Sales", "Sales", "Purchase"]
    assert document.vouchers[0].tax_breakdown[0].component == "CGST"
    assert document.vouchers[1].tax_breakdown[0].component == "IGST"
    assert document.vouchers[2].shortcut == "F9"
    assert document.vouchers[0].items[0].gst_rate == 18
    assert document.vouchers[2].items[0].gst_rate == 18
    assert document.stock_item_defaults[1].gst_rate == 12


def test_demo_xml_round_trips_to_canonical_xml():
    document = parse_demo_xml(SAMPLE_TEXT)
    assert parse_demo_xml(export_demo_xml(document)) == document


def test_demo_xml_rejects_tally_xml_and_entity_declarations():
    with pytest.raises(GSTDemoXMLError, match="Expected TallyEntryGSTDemo"):
        parse_demo_xml("<ENVELOPE />")
    with pytest.raises(GSTDemoXMLError, match="DOCTYPE"):
        parse_demo_xml('<!DOCTYPE foo [<!ENTITY x "x">]><TallyEntryGSTDemo />')


def test_demo_model_rejects_wrong_invoice_total_and_unbalanced_entries():
    document = parse_demo_xml(SAMPLE_TEXT)
    voucher = document.vouchers[0].model_copy(update={"invoice_total": 1})
    with pytest.raises(ValueError, match="Invoice total"):
        GSTDemoDocument(company=document.company, vouchers=[voucher])

    voucher = document.vouchers[0].model_copy(update={"ledger_entries": document.vouchers[0].ledger_entries[:-1]})
    with pytest.raises(ValueError, match="balance"):
        GSTDemoDocument(company=document.company, vouchers=[voucher])


def test_gst_demo_xml_validate_and_export_routes(server, api, ws_url, org_id):
    from tests.test_bridge_integration import setup_company

    _, _, company_id = setup_company(server, api, ws_url, org_id)
    validated = api.post(f"/companies/{company_id}/gst/xml/validate", json={"xml": SAMPLE_TEXT})
    assert validated.status_code == 200, validated.text
    result = validated.json()
    assert (result["voucher_count"], result["sales_count"], result["purchase_count"]) == (3, 2, 1)
    assert result["taxable_value"] == "17000.00"
    assert result["tax_total"] == "3060.00"
    assert result["tax_by_component"] == {"CGST": "1080.00", "SGST": "1080.00", "IGST": "900.00"}
    assert result["invoice_total"] == "20060.00"
    assert result["import_ready"] is False

    exported = api.post(f"/companies/{company_id}/gst/xml/export", json={"xml": SAMPLE_TEXT})
    assert exported.status_code == 200
    assert exported.headers["content-type"].startswith("application/xml")
    assert parse_demo_xml(exported.text).vouchers == parse_demo_xml(SAMPLE_TEXT).vouchers
    invalid = api.post(f"/companies/{company_id}/gst/xml/validate", json={"xml": "<ENVELOPE />"})
    assert invalid.status_code == 422
