"""Document Center: stored files, XML / Excel / CSV / PDF voucher imports, and report exports."""

import io
import json
import sys
import uuid
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

from app.core.config import get_settings
from tests.conftest import db_exec, uid
from tests.data_bridge import entry, voucher
from tests.test_bridge_integration import run, setup_company
from tests.test_reads_inventory_reports import BASE as REPORT_BASE, VOUCHERS as REPORT_VOUCHERS
from tests.test_reads_masters_vouchers import Ctx, VTYPES

TODAY = date.today()
D = lambda n: (TODAY - timedelta(days=n)).isoformat()  # noqa: E731
PDF = b"%PDF-1.4\n1 0 obj<<>>endobj\n%%EOF\n"
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32
LEDGER_ROWS = [{"name": n, "parent": "Current Assets", "openingbalance": "0", "closingbalance": "0"} for n in ("Rent", "Cash", "ABC Traders", "Sales Account")]
MASTERS = {"ledger": LEDGER_ROWS, "voucher_type": VTYPES}


@pytest.fixture(autouse=True)
def private_storage(tmp_path, monkeypatch):
    monkeypatch.setattr(get_settings(), "documents_dir", str(tmp_path / "docs"))
    return tmp_path / "docs"


@pytest.fixture(autouse=True)
def active_upload_plan(api, org_id):
    db_exec(
        "UPDATE organization_subscriptions SET status='active', expires_at=:expires_at WHERE organization_id=:org_id",
        expires_at=(datetime.now(timezone.utc) + timedelta(days=28)).isoformat(),
        org_id=uid(org_id),
    )


def upload(ctx: Ctx, name: str, content: bytes, **form):
    r, _ = ctx.call("POST", "/documents", files={"file": (name, content)}, data=form)
    return r


def ctx_for(server, api, ws_url, org_id, **data) -> Ctx:
    return Ctx(server, api, ws_url, org_id, **data)


# ------------------------------------------------------------------ files

def test_upload_list_filter_download_delete(server, api, ws_url, org_id, private_storage):
    ctx = ctx_for(server, api, ws_url, org_id)
    r = upload(ctx, "Bill 1.pdf", PDF, note="  October bill ")
    assert r.status_code == 201, r.text
    doc = r.json()
    assert doc["kind"] == "pdf" and doc["filename"] == "Bill 1.pdf" and doc["size_bytes"] == len(PDF) and doc["note"] == "October bill"
    assert doc["content_type"] == "application/pdf" and len(doc["sha256"]) == 64
    stored = list(private_storage.iterdir())
    assert len(stored) == 1 and stored[0].name != "Bill 1.pdf" and stored[0].suffix == ".pdf"          # generated name on disk

    assert upload(ctx, "scan.png", PNG, kind="invoice").json()["kind"] == "invoice"
    page, _ = ctx.call("GET", "/documents")
    assert page.json()["total"] == 2 and page.json()["counts_by_kind"] == {"pdf": 1, "invoice": 1}
    assert [d["filename"] for d in ctx.call("GET", "/documents", params={"kind": "pdf"})[0].json()["items"]] == ["Bill 1.pdf"]
    assert [d["filename"] for d in ctx.call("GET", "/documents", params={"search": "SCAN"})[0].json()["items"]] == ["scan.png"]
    assert ctx.call("GET", "/documents", params={"kind": "nonsense"})[0].status_code == 422
    assert ctx.call("GET", f"/documents/{doc['id']}")[0].json()["id"] == doc["id"]

    dl, _ = ctx.call("GET", f"/documents/{doc['id']}/download")
    assert dl.status_code == 200 and dl.content == PDF
    assert "attachment" in dl.headers["content-disposition"] and dl.headers["x-content-type-options"] == "nosniff"

    assert ctx.call("DELETE", f"/documents/{doc['id']}")[0].status_code == 204
    assert ctx.call("GET", f"/documents/{doc['id']}")[0].status_code == 404
    assert len(list(private_storage.iterdir())) == 1                                                  # the file is gone too


def test_pdf_requires_ocr_when_any_page_has_no_embedded_text(monkeypatch):
    from app.domains.documents.parsers import pdf_requires_ocr

    class Page:
        def __init__(self, text):
            self.text = text

        def extract_text(self):
            return self.text

    class Pdf:
        def __init__(self, pages):
            self.pages = pages

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

    pages = [Page("Invoice number 1234567890 with embedded text")]
    monkeypatch.setitem(sys.modules, "pdfplumber", SimpleNamespace(open=lambda _source: Pdf(pages)))
    assert pdf_requires_ocr(b"%PDF") is False

    pages.append(Page(""))
    assert pdf_requires_ocr(b"%PDF") is True


def test_text_pdf_upload_uses_text_parser_and_does_not_require_ocr(server, api, ws_url, org_id, monkeypatch):
    from app.domains.documents import parsers

    parsed_text_pdf = []
    monkeypatch.setattr(parsers, "pdf_requires_ocr", lambda _data: False)

    def parse_text_pdf(*_args):
        parsed_text_pdf.append(True)
        return parsers.Parsed(vouchers=[])

    monkeypatch.setattr(parsers, "parse_invoice_pdf", parse_text_pdf)
    ctx = ctx_for(server, api, ws_url, org_id)
    document = upload(ctx, "text-invoice.pdf", PDF, kind="invoice").json()

    assert document["ocr_required"] is False
    db_exec("UPDATE documents SET import_state='{}' WHERE id=:id", id=uid(document["id"]))
    listed, _ = ctx.call("GET", "/documents", params={"kind": "invoice"})
    assert next(item for item in listed.json()["items"] if item["id"] == document["id"])["ocr_required"] is False

    preview, _ = ctx.call("GET", f"/documents/{document['id']}/import/preview")
    assert preview.status_code == 200 and parsed_text_pdf

    ocr, _ = ctx.call("PUT", f"/documents/{document['id']}/import/ocr", json={"pages": ["Reviewed OCR text"]})
    assert ocr.status_code == 422


def test_trial_subscription_can_upload_documents(server, api, ws_url, org_id):
    db_exec(
        "UPDATE organization_subscriptions SET status='trial', expires_at=:expires_at WHERE organization_id=:org_id",
        expires_at=(datetime.now(timezone.utc) + timedelta(days=2)).isoformat(),
        org_id=uid(org_id),
    )
    ctx = ctx_for(server, api, ws_url, org_id)

    response = upload(ctx, "trial-bill.pdf", PDF)

    assert response.status_code == 201
    assert response.json()["filename"] == "trial-bill.pdf"


def test_uploaded_documents_expire_after_24_hours_but_recent_and_locked_files_remain(server, api, ws_url, org_id, private_storage):
    ctx = ctx_for(server, api, ws_url, org_id)
    expired = upload(ctx, "expired.pdf", b"%PDF-1.4 expired").json()
    expired_file = next(private_storage.iterdir())
    recent = upload(ctx, "recent.pdf", b"%PDF-1.4 recent").json()
    locked = upload(ctx, "posting.xlsx", b"PK\x03\x04" + b"x" * 24).json()
    old = (datetime.now(timezone.utc) - timedelta(hours=25)).strftime("%Y-%m-%d %H:%M:%S.%f")
    lock = datetime.now(timezone.utc).isoformat()
    db_exec("UPDATE documents SET created_at=:created_at WHERE id=:id", created_at=old, id=uid(expired["id"]))
    db_exec(
        "UPDATE documents SET created_at=:created_at, import_state=:state WHERE id=:id",
        created_at=old,
        state=json.dumps({"_lock": lock}),
        id=uid(locked["id"]),
    )

    from app.domains.documents.service import cleanup_expired_documents

    assert run(cleanup_expired_documents()) == 1
    assert ctx.call("GET", f"/documents/{expired['id']}")[0].status_code == 404
    assert ctx.call("GET", f"/documents/{recent['id']}")[0].status_code == 200
    assert ctx.call("GET", f"/documents/{locked['id']}")[0].status_code == 200
    assert not expired_file.exists()
    assert len(list(private_storage.iterdir())) == 2


def test_document_metadata_can_be_edited_without_changing_stored_file(server, api, ws_url, org_id, private_storage):
    ctx = ctx_for(server, api, ws_url, org_id)
    doc = upload(ctx, "bill.pdf", PDF, note="Old note").json()
    update, _ = ctx.call("PATCH", f"/documents/{doc['id']}", json={
        "filename": "November bill.pdf",
        "note": "Reviewed",
        "category": "Invoices",
        "tags": ["tax", " reviewed ", "tax"],
    })
    assert update.status_code == 200, update.text
    result = update.json()
    assert result["filename"] == "November bill.pdf"
    assert result["note"] == "Reviewed"
    assert result["meta"]["category"] == "Invoices"
    assert result["meta"]["tags"] == ["tax", "reviewed"]
    assert len(list(private_storage.iterdir())) == 1
    assert ctx.call("PATCH", f"/documents/{doc['id']}", json={"filename": "bill.exe"})[0].status_code == 422
    cleared, _ = ctx.call("PATCH", f"/documents/{doc['id']}", json={"note": None, "tags": [], "category": ""})
    assert cleared.status_code == 200
    assert cleared.json()["note"] is None and "tags" not in cleared.json()["meta"] and "category" not in cleared.json()["meta"]


def test_excel_and_csv_document_filters_are_distinct(server, api, ws_url, org_id):
    ctx = ctx_for(server, api, ws_url, org_id)
    csv = upload(ctx, "transactions.csv", b"Date,Voucher Type,Ledger,Debit,Credit\n2026-11-01,Journal,Cash,100,100\n")
    workbook = upload(ctx, "transactions.xlsx", b"PK\x03\x04" + b"\x00" * 24)
    assert csv.status_code == 201 and csv.json()["kind"] == "excel"
    assert workbook.status_code == 201 and workbook.json()["kind"] == "excel"
    csv_items = ctx.call("GET", "/documents", params={"kind": "excel", "extension": "csv"})[0].json()["items"]
    xlsx_items = ctx.call("GET", "/documents", params={"kind": "excel", "extension": "xlsx"})[0].json()["items"]
    assert [document["filename"] for document in csv_items] == ["transactions.csv"]
    assert [document["filename"] for document in xlsx_items] == ["transactions.xlsx"]
    assert ctx.call("GET", "/documents", params={"kind": "pdf", "extension": "csv"})[0].status_code == 422


def test_upload_rejects_wrong_type_content_empty_unknown_and_oversize(server, api, ws_url, org_id, monkeypatch, private_storage):
    ctx = ctx_for(server, api, ws_url, org_id)
    assert upload(ctx, "evil.pdf", b"MZ\x90\x00 not a pdf").status_code == 415                        # extension lies about content
    assert upload(ctx, "pic.png", PDF).status_code == 415
    assert upload(ctx, "bin.xml", b"<a/>\x00\x01\x02").status_code == 415                               # NUL bytes in a text file
    assert upload(ctx, "empty.pdf", b"").status_code == 422
    assert upload(ctx, "noext", PDF).status_code == 415
    assert upload(ctx, "macro.exe", b"MZ").status_code == 415
    assert upload(ctx, "a.pdf", PDF, kind="excel").status_code == 415                                   # a PDF is not an Excel import
    assert upload(ctx, "a.pdf", PDF, kind="export").status_code == 422                                  # exports are generated, never uploaded
    assert upload(ctx, "legacy.xls", b"\xd0\xcf\x11\xe0").status_code == 415
    monkeypatch.setattr(get_settings(), "documents_max_upload_bytes", 1024)
    big = upload(ctx, "big.pdf", PDF + b"x" * 2048)
    assert big.status_code == 413 and "limit" in big.json()["detail"]
    assert list(private_storage.iterdir()) == []                                                # nothing left behind by any rejection


@pytest.mark.parametrize(
    ("subscription_status", "expires_at"),
    [
        ("legacy", None),
        ("pending", None),
        ("active", (datetime.now(timezone.utc) - timedelta(days=1)).isoformat()),
    ],
)
def test_document_upload_requires_an_active_subscription(
    server, api, ws_url, org_id, private_storage, subscription_status, expires_at
):
    ctx = ctx_for(server, api, ws_url, org_id)
    db_exec(
        "UPDATE organization_subscriptions SET status=:status, expires_at=:expires_at WHERE organization_id=:org_id",
        status=subscription_status,
        expires_at=expires_at,
        org_id=uid(org_id),
    )

    response = upload(ctx, "bill.pdf", PDF)

    assert response.status_code == 402
    assert "active subscription" in response.json()["detail"].lower()
    assert not private_storage.exists() or list(private_storage.iterdir()) == []


def test_duplicate_upload_is_refused_but_other_kinds_may_share_bytes(server, api, ws_url, org_id):
    ctx = ctx_for(server, api, ws_url, org_id)
    first = upload(ctx, "a.pdf", PDF).json()
    again = upload(ctx, "renamed.pdf", PDF)
    assert again.status_code == 409 and first["id"] in again.json()["detail"]
    assert upload(ctx, "a.pdf", PDF, kind="invoice").status_code == 201            # same bytes as a scanned invoice is a different document
    assert ctx.call("GET", "/documents")[0].json()["total"] == 2


def test_hostile_filenames_never_touch_the_filesystem_path(server, api, ws_url, org_id, private_storage):
    ctx = ctx_for(server, api, ws_url, org_id)
    r = upload(ctx, "../../etc/passwd.pdf", PDF)
    assert r.status_code == 201 and r.json()["filename"] == "passwd.pdf"
    from app.domains.documents.storage import clean_filename
    assert clean_filename("a\x00b\x1f\x7f.pdf") == "ab.pdf" and clean_filename("..\\..\\x.pdf") == "x.pdf" and clean_filename("\x00") == "document"
    assert len(clean_filename("n" * 400 + ".pdf")) == 255
    assert all(p.parent == private_storage for p in private_storage.iterdir())
    assert upload(ctx, "C:\\Windows\\sys.pdf", PDF + b"1").json()["filename"] == "sys.pdf"


def test_documents_are_private_to_their_organization(server, api, ws_url, org_id):
    ctx = ctx_for(server, api, ws_url, org_id)
    doc = upload(ctx, "secret.pdf", PDF).json()
    with httpx.Client(base_url=server + "/api/v1", timeout=15) as other:
        email = f"o{uuid.uuid4().hex[:10]}@example.com"
        assert other.post("/auth/register", json={"full_name": "Other", "organization_name": "Other Org " + uuid.uuid4().hex[:5], "email": email, "contact_phone": "9876543210", "password": "Valid-Passw0rd"}).status_code == 201
        other.headers["Authorization"] = "Bearer " + other.cookies.get("tallyentry_token"); other.cookies.clear()
        for method, path in (("GET", ""), ("GET", f"/{doc['id']}"), ("GET", f"/{doc['id']}/download"), ("DELETE", f"/{doc['id']}")):
            assert other.request(method, f"/companies/{ctx.company_id}/documents{path}").status_code == 404, path
        assert other.get(f"/companies/{ctx.company_id}/exports").status_code == 404
    assert ctx.call("GET", f"/documents/{doc['id']}")[0].status_code == 200
    unauth = httpx.get(server + f"/api/v1/companies/{ctx.company_id}/documents")
    assert unauth.status_code == 401


def test_same_company_other_document_id_and_missing_file(server, api, ws_url, org_id, private_storage):
    ctx = ctx_for(server, api, ws_url, org_id)
    assert ctx.call("GET", f"/documents/{uuid.uuid4()}")[0].status_code == 404
    assert ctx.call("GET", "/documents/not-a-uuid")[0].status_code == 422
    doc = upload(ctx, "gone.pdf", PDF).json()
    for p in private_storage.iterdir():
        p.unlink()
    assert ctx.call("GET", f"/documents/{doc['id']}/download")[0].status_code == 410


def test_successful_document_changes_are_recorded_in_audit_log(server, api, ws_url, org_id):
    ctx = ctx_for(server, api, ws_url, org_id)
    uploaded = upload(ctx, "audit.pdf", PDF)
    assert uploaded.status_code == 201

    response = api.get("/audit-logs", params={"limit": 50})
    assert response.status_code == 200, response.text
    entries = response.json()["items"]
    event = next(
        entry for entry in entries
        if entry["resource"].endswith("/documents") and entry["company_id"] == ctx.company_id
    )
    assert event["action"] == "POST"
    assert event["actor_user_id"] == api.get("/auth/me").json()["user"]["id"]
    assert event["status_code"] == 201


# ------------------------------------------------------------------ XML import

def tally_xml(*vouchers: str, extra: str = "") -> bytes:
    return f"<ENVELOPE><BODY><DATA><TALLYMESSAGE>{extra}{''.join(vouchers)}</TALLYMESSAGE></DATA></BODY></ENVELOPE>".encode()


def xml_voucher(number="J-1", vtype="Journal", day="20261105", dr="Rent", cr="Cash", amount="100.00", action="Create", extra="") -> str:
    return (f'<VOUCHER VCHTYPE="{vtype}" ACTION="{action}"><DATE>{day}</DATE><VOUCHERNUMBER>{number}</VOUCHERNUMBER><NARRATION>Test</NARRATION>'
            f"<ALLLEDGERENTRIES.LIST><LEDGERNAME>{dr}</LEDGERNAME><AMOUNT>-{amount}</AMOUNT></ALLLEDGERENTRIES.LIST>"
            f"<ALLLEDGERENTRIES.LIST><LEDGERNAME>{cr}</LEDGERNAME><AMOUNT>{amount}</AMOUNT></ALLLEDGERENTRIES.LIST>{extra}</VOUCHER>")


def test_xml_preview_reads_vouchers_and_flags_what_cannot_be_posted(server, api, ws_url, org_id):
    ctx = ctx_for(server, api, ws_url, org_id)
    stock = "<ALLINVENTORYENTRIES.LIST><STOCKITEMNAME>Widget</STOCKITEMNAME><AMOUNT>100.00</AMOUNT></ALLINVENTORYENTRIES.LIST>"
    xml = tally_xml(xml_voucher("J-1"), xml_voucher("S-1", "Sales", extra=stock), xml_voucher("J-3", action="Cancel"),
                    xml_voucher("J-4", amount="10.00").replace("<AMOUNT>10.00</AMOUNT>", "<AMOUNT>9.00</AMOUNT>"),
                    extra="<LEDGER NAME='Old'><NAME>Old</NAME></LEDGER>")
    doc = upload(ctx, "tally.xml", xml).json()
    r, _ = ctx.call("GET", f"/documents/{doc['id']}/import/preview")
    assert r.status_code == 200, r.text
    p = r.json()
    assert p["kind"] == "xml" and p["valid_count"] == 1 and p["error_count"] == 3 and p["checked_against_tally"] is False
    ok = p["vouchers"][0]
    assert ok["reference"] == "J-1" and ok["date"] == "2026-11-05" and ok["voucher_type"] == "Journal" and ok["total"] == "100.00" and ok["errors"] == []
    assert ok["lines"] == [{"ledger": "Rent", "amount": "100.00", "side": "Dr", "is_party": False}, {"ledger": "Cash", "amount": "100.00", "side": "Cr", "is_party": False}]
    assert any("stock item lines" in e for e in p["vouchers"][1]["errors"])
    assert any("not imported" in e for e in p["vouchers"][2]["errors"])
    assert any("does not equal" in e for e in p["vouchers"][3]["errors"])
    assert any("master record" in w for w in p["warnings"])


def test_xml_with_dtd_entities_or_garbage_is_refused(server, api, ws_url, org_id):
    ctx = ctx_for(server, api, ws_url, org_id)
    bomb = b'<?xml version="1.0"?><!DOCTYPE lolz [<!ENTITY a "aaaaaaaaaa"><!ENTITY b "&a;&a;&a;&a;">]><ENVELOPE>&b;</ENVELOPE>'
    for payload, why in ((bomb, "DOCTYPE"), (b"<ENVELOPE><unclosed>", "well-formed")):
        doc = upload(ctx, f"{why}.xml", payload).json()
        r, _ = ctx.call("GET", f"/documents/{doc['id']}/import/preview")
        assert r.status_code == 422 and why.lower() in r.json()["detail"].lower() or "DOCTYPE" in r.json()["detail"], r.text


def test_xml_in_utf16_with_tally_invalid_char_references(server, api, ws_url, org_id):
    ctx = ctx_for(server, api, ws_url, org_id)
    text = tally_xml(xml_voucher("J-1").replace("<NARRATION>Test</NARRATION>", "<NARRATION>A&#4;B</NARRATION>")).decode()
    doc = upload(ctx, "u16.xml", b"\xff\xfe" + text.encode("utf-16-le")).json()
    p = ctx.call("GET", f"/documents/{doc['id']}/import/preview")[0].json()
    assert p["valid_count"] == 1 and p["vouchers"][0]["narration"] == "AB"


def test_import_preview_rejects_documents_that_are_not_importable(server, api, ws_url, org_id):
    ctx = ctx_for(server, api, ws_url, org_id)
    pdf = upload(ctx, "a.pdf", PDF).json()
    assert ctx.call("GET", f"/documents/{pdf['id']}/import/preview")[0].status_code == 422
    assert ctx.call("POST", f"/documents/{pdf['id']}/import/post", json={})[0].status_code == 422


def test_pdf_invoice_parser_groups_pages_keeps_repeated_items_and_matches_company_gstin():
    from app.domains.documents.parsers import parse_invoice_pdf_pages

    seller_gstin = "23AFIFS0964A1ZB"
    buyer_gstin = "09CGCPJ8826R1ZJ"
    header = f"""GSTIN : {seller_gstin}
TAX INVOICE
SHREE SHARDA GARMENTS
Invoice No. : 2607
Dated : 23-11-2026
Place of Supply : Uttar Pradesh (09)  Station : Khalilabad
Billed to :                           Shipped to :
TEZAS GARMENTS                        TEZAS GARMENTS
GSTIN / UIN : {buyer_gstin}         GSTIN / UIN : {buyer_gstin}
S.N. Description of Goods  HSN/SAC Qty. Unit List Price Discount Price Amount
"""
    page_one = header + "1. SALWAR SUIT 620429 1.00 Pcs. 100,000.00 0.00 % 100,000.00 100,000.00\n"
    page_two = header + """2. SALWAR SUIT 620429 2.00 Pcs. 100,000.00 0.00 % 100,000.00 200,000.00
Less : Discount @ 10.00 % 30,000.00
Add : IGST @ 5.00 % 13,500.00
Less : Rounded Off (-) 0.50
Grand Total 3.00 Pcs. Rs 2,83,499.50
"""

    sales_parsed = parse_invoice_pdf_pages([page_one, page_two], "test", seller_gstin)
    sales = sales_parsed.vouchers[0]
    assert (sales.voucher_type, sales.date.isoformat(), sales.reference, sales.party, sales.gstin) == (
        "Sales", "2026-11-23", "2607", "TEZAS GARMENTS", buyer_gstin,
    )
    assert (sales.seller_name, sales.seller_gstin, sales.buyer_name, sales.buyer_gstin) == (
        "SHREE SHARDA GARMENTS",
        seller_gstin,
        "TEZAS GARMENTS",
        buyer_gstin,
    )
    assert len(sales.inventory) == 2
    assert [item.stock_item for item in sales.inventory] == ["SALWAR SUIT", "SALWAR SUIT"]
    assert [item.direction for item in sales.inventory] == ["out", "out"]
    assert sales.inventory[0].hsn_code == "620429"
    assert sales.inventory[0].unit == "Pcs" and sales.inventory[1].amount == Decimal("200000.00")
    assert [(line.ledger, line.amount, line.is_debit) for line in sales.lines] == [
        ("Sales Account", Decimal("300000.00"), False),
        ("Discount Allowed", Decimal("30000.00"), True),
        ("Output IGST", Decimal("13500.00"), False),
        ("Round Off", Decimal("0.50"), True),
        ("TEZAS GARMENTS", Decimal("283499.50"), True),
    ]
    assert sales.errors == []
    assert sales_parsed.warnings == []
    assert sales.debit == sales.credit == Decimal("313500.00")
    assert sales.invoice_total == Decimal("283499.50")

    purchase_parsed = parse_invoice_pdf_pages([page_one, page_two], "test", buyer_gstin)
    purchase = purchase_parsed.vouchers[0]
    assert purchase.voucher_type == "Purchase" and purchase.party == "SHREE SHARDA GARMENTS"
    assert purchase.supplier_reference == "2607" and purchase.inventory[0].direction == "in"
    assert purchase_parsed.warnings == []
    assert purchase.errors == [] and purchase.debit == purchase.credit == Decimal("313500.00")
    assert purchase.invoice_total == Decimal("283499.50")


def test_pdf_invoice_parser_supports_tally_print_invoice_layout():
    from app.domains.documents.parsers import parse_invoice_pdf_pages

    seller_gstin = "09CXJPK6859F1ZW"
    buyer_gstin = "09IXCPS4067N1ZK"
    page = f"""Tax Invoice
Invoice No.                 Dated
M/S RADHEY KISHAN TRADERS   637              23-Nov-26
GSTIN/UIN: {seller_gstin}
Buyer (Bill to)
Aarti Vastralay
GSTIN/UIN: {buyer_gstin}
Sl No. Description of Goods HSN/SAC Quantity Rate per Disc. % Amount
1 BABY SUIT 620429 150 PCS 118.00 PCS 17,700.00
2 T.SHIRT ART NO.101/DAUNSHOLDER 610990 124 PCS 165.00 PCS 20,460.00
CGST 954.00
SGST 954.00
Total 274 PCS Rs 40,068.00
"""

    purchase = parse_invoice_pdf_pages([page], "invoice.pdf", buyer_gstin).vouchers[0]

    assert (purchase.voucher_type, purchase.date.isoformat(), purchase.reference) == (
        "Purchase", "2026-11-23", "637",
    )
    assert purchase.party == "M/S RADHEY KISHAN TRADERS"
    assert purchase.gstin == seller_gstin
    assert (purchase.seller_name, purchase.seller_gstin, purchase.buyer_name, purchase.buyer_gstin) == (
        "M/S RADHEY KISHAN TRADERS",
        seller_gstin,
        "Aarti Vastralay",
        buyer_gstin,
    )
    assert [(item.stock_item, item.quantity, item.unit, item.rate, item.amount) for item in purchase.inventory] == [
        ("BABY SUIT", Decimal("150"), "Pcs", Decimal("118.00"), Decimal("17700.00")),
        ("T.SHIRT ART NO.101/DAUNSHOLDER", Decimal("124"), "Pcs", Decimal("165.00"), Decimal("20460.00")),
    ]
    assert purchase.invoice_total == Decimal("40068.00")
    assert [(line.ledger, line.amount) for line in purchase.lines] == [
        ("Purchase Account", Decimal("38160.00")),
        ("Input CGST", Decimal("954.00")),
        ("Input SGST", Decimal("954.00")),
        ("M/S RADHEY KISHAN TRADERS", Decimal("40068.00")),
    ]
    assert purchase.lines[0].is_inventory_accounting is True
    assert all(item.accounting_ledger_candidates == ("Purchase Account", "Purchases", "Purchase")
               for item in purchase.inventory)
    from app.domains.documents.service import _check_against_tally
    _check_against_tally(
        purchase,
        {name.casefold(): name for name in ("Purchase Account", "Input CGST", "Input SGST", "M/S RADHEY KISHAN TRADERS")},
        {"purchase": "Purchase"},
        {item.stock_item.casefold(): item.stock_item for item in purchase.inventory},
        {"pcs": "PCS"},
    )
    assert all(item.accounting_ledger == "Purchase Account" for item in purchase.inventory)
    assert all(item.unit == "PCS" for item in purchase.inventory)
    assert purchase.errors == []

    _check_against_tally(
        purchase,
        {name.casefold(): name for name in ("Purchase Account", "Input CGST", "Input SGST", "M/S RADHEY KISHAN TRADERS")},
        {"purchase": "Purchase"},
        {item.stock_item.casefold(): item.stock_item for item in purchase.inventory},
        {"nos": "Nos"},
    )
    assert "Unit 'PCS' does not exist in Tally." in purchase.errors


def test_apply_voucher_edits_preserves_seller_and_buyer_names():
    from app.domains.documents.parsers import parse_invoice_pdf_pages
    from app.domains.documents.schemas import ImportVoucherEdit
    from app.domains.documents.service import _apply_voucher_edits, _voucher_out

    seller_gstin = "09CXJPK6859F1ZW"
    buyer_gstin = "09IXCPS4067N1ZK"
    page = f"""Tax Invoice
Invoice No.                 Dated
M/S RADHEY KISHAN TRADERS   637              23-Nov-26
GSTIN/UIN: {seller_gstin}
Buyer (Bill to)
Aarti Vastralay
GSTIN/UIN: {buyer_gstin}
Sl No. Description of Goods HSN/SAC Quantity Rate per Disc. % Amount
1 BABY SUIT 620429 150 PCS 118.00 PCS 17,700.00
CGST 442.50
SGST 442.50
Total 150 PCS Rs 18,585.00
"""
    sales = parse_invoice_pdf_pages([page], "invoice.pdf", seller_gstin).vouchers[0]
    assert sales.voucher_type == "Sales"

    # Updating only buyer_name and party updates buyer_name while preserving seller_name.
    res1 = _apply_voucher_edits(
        [sales],
        [
            ImportVoucherEdit(
                index=1,
                voucher_type="Sales",
                date=sales.date,
                reference=sales.reference,
                narration=sales.narration,
                party="AARTI VASTRALAY LEDGER",
                seller_name=sales.seller_name,
                buyer_name="AARTI VASTRALAY LEDGER",
                gstin="09IXCPS4067N1ZK",
                place_of_supply=sales.place_of_supply,
                invoice_total=sales.invoice_total,
                lines=[],
            )
        ],
    )
    sales_after_buyer = res1[0] if res1 else sales
    out = _voucher_out(sales_after_buyer, {})
    assert out.party == "AARTI VASTRALAY LEDGER"
    assert out.seller_name == "M/S RADHEY KISHAN TRADERS"
    assert out.buyer_name == "AARTI VASTRALAY LEDGER"
    assert any(line.is_party and line.ledger == "AARTI VASTRALAY LEDGER" for line in out.lines)

    # Updating only seller_name keeps buyer_name intact.
    res2 = _apply_voucher_edits(
        [sales_after_buyer],
        [
            ImportVoucherEdit(
                index=1,
                voucher_type="Sales",
                date=sales.date,
                reference=sales.reference,
                narration=sales.narration,
                party="AARTI VASTRALAY LEDGER",
                seller_name="RADHEY KISHAN TRADING CO",
                gstin="09IXCPS4067N1ZK",
                place_of_supply=sales.place_of_supply,
                invoice_total=sales.invoice_total,
                lines=[],
            )
        ],
    )
    out_after = _voucher_out(res2[0] if res2 else sales_after_buyer, {})
    assert out_after.seller_name == "RADHEY KISHAN TRADING CO"
    assert out_after.buyer_name == "AARTI VASTRALAY LEDGER"


def test_pdf_invoice_header_recovers_number_and_date_from_separate_ocr_lines():
    from app.domains.documents.parsers import _pdf_header

    header = _pdf_header("""Tax Invoice
M/S RADHEY KISHAN TRADERS
Invoice No.
Dated
637
23-Nov-26
Delivery Note
""")

    assert header is not None
    assert header["number"] == "637"
    assert header["date"].isoformat() == "2026-11-23"


def test_pdf_invoice_header_recovers_values_after_interleaved_table_labels():
    from app.domains.documents.parsers import _pdf_header

    header = _pdf_header("""Tax Invoice
Invoice No.
Dated
Delivery Note
Mode/Terms of Payment
Reference No. & Date
Other References
637
23-Nov-26
""")

    assert header is not None
    assert header["number"] == "637"
    assert header["date"].isoformat() == "2026-11-23"


def test_pdf_invoice_header_recovers_values_when_ocr_drops_field_labels():
    from app.domains.documents.parsers import _pdf_header

    header = _pdf_header("""Tax Invoice
Mehandi Katra Bardahiya Bazar 637 23-Nov-26
Khalilabadsantkabit Nagar Delivery Note Mode/Terms of Payment
GSTIN/UIN: 09CXJPK6859F1ZW
Consignee (Ship to)
""")

    assert header is not None
    assert header["number"] == "637"
    assert header["date"].isoformat() == "2026-11-23"


def test_tally_invoice_parser_handles_ocr_table_borders_and_missing_total_label():
    from app.domains.documents.parsers import parse_invoice_pdf_pages

    seller_gstin = "09CXJPK6859F1ZW"
    buyer_gstin = "09IXCPS4067N1ZK"
    page = f"""Tax Invoice
Mehandi Katra Bardahiya Bazar 637 23-Nov-26
Khalilabadsantkabit Nagar Delivery Note Mode/Terms of Payment
GSTIN/UIN: {seller_gstin}
Consignee (Ship to)
Aarti Vastralay
GSTIN/UIN : {buyer_gstin}
Buyer (Bill to)
Aarti Vastralay
GSTIN/UIN : {buyer_gstin}
No.
1| BABY SUIT                                      61119090 | 150 PCS      118.00 | PCS                17,700.00
2|T.SHIRT ART NO.101/DAUNSHOLDER 610990    124 PCS    165.00 | PCS            20,460.00
38,160.00
CGST|                                                                954.00
SGST                                                                954.00
mw] = J274pcs|] | | [¥40,068.00
Declaration                                                                                          for M/S RADHEY KISHAN TRADERS
"""

    parsed = parse_invoice_pdf_pages([page], "invoice.jpg", buyer_gstin)
    voucher = parsed.vouchers[0]

    assert (voucher.date.isoformat(), voucher.reference, voucher.party, voucher.invoice_total) == (
        "2026-11-23", "637", "M/S RADHEY KISHAN TRADERS", Decimal("40068.00"),
    )
    assert [(item.stock_item, item.quantity, item.amount) for item in voucher.inventory] == [
        ("BABY SUIT", Decimal("150"), Decimal("17700.00")),
        ("T.SHIRT ART NO.101/DAUNSHOLDER", Decimal("124"), Decimal("20460.00")),
    ]
    assert voucher.errors == []
    assert parsed.warnings == [
        "Invoice '637' grand total could not be matched by its label and was inferred from another row with the same extracted quantity; verify it against the original."
    ]


def test_pdf_invoice_parser_supports_two_cement_invoices_with_three_decimal_amounts():
    from app.domains.documents.parsers import parse_invoice_pdf_pages

    seller_gstin = "09AACHP1748N1ZP"
    buyer_gstin = "09BADPG1416J1ZY"

    def page(number: str, date_text: str) -> str:
        return f"""TAX INVOICE
Original For Recipient
Invoice No. e-Way Bill No. Dated
AGRAWAL FERTILIZERS  {number} {date_text}
GSTIN/UIN: {seller_gstin}
Consignee (Ship to)
Goswami Khad Bhandar
GSTIN/UIN: {buyer_gstin}
Sl Description of Goods HSN/SAC Quantity Rate Rate per Amount
1 Cement Ultratech 25232930 200.00 BAG 335.000 283.898 BAG 56,779.600
CGST 5,110.164
SGST 5,110.164
Total 200.00 BAG Rs 67,000.000
"""

    result = parse_invoice_pdf_pages(
        [page("506/AF/CEM", "12-Oct-26"), page("527/AF/CEM", "29-Oct-26")],
        "cement.pdf",
        buyer_gstin,
    )

    assert [(v.date.isoformat(), v.reference, v.party, v.invoice_total) for v in result.vouchers] == [
        ("2026-10-12", "506/AF/CEM", "AGRAWAL FERTILIZERS", Decimal("67000.00")),
        ("2026-10-29", "527/AF/CEM", "AGRAWAL FERTILIZERS", Decimal("67000.00")),
    ]
    for voucher in result.vouchers:
        assert len(voucher.inventory) == 1
        assert voucher.inventory[0].rate == Decimal("283.8980")
        assert voucher.inventory[0].amount == Decimal("56779.60")
        assert voucher.errors == []


def test_pdf_invoice_parser_supports_supplier_invoice_without_hsn_column():
    from app.domains.documents.parsers import parse_invoice_pdf_pages

    buyer_gstin = "14BPVPG0370J1ZR"
    supplier_gstin = "07AABFS5465N1ZP"
    page = f"""INVOICE
Invoice No. Dated
SHIV SHANKAR TRADER
MAKHRELUI VILLAGE/SENAPATI BAZAAR, 174 26-Oct-26
GSTIN/UIN: {buyer_gstin}
Consignee (Ship to)
SHIV SHANKAR TRADER
Supplier (Bill from)
SINGLA PLASTICS
GSTIN/UIN: {supplier_gstin}
Sl Description of Goods and Services Quantity Rate per Disc. % Amount
1 SCHOOL SHOE ART NO a-1 4*6 108.00 PRS 135.00 PRS 14,580.00
2 SCHOOL SHOE ART NO a-1 7*8/7*9 90.00 PRS 160.00 PRS 14,400.00
3 SCHOOL SHOE ART NO D-4 8*10 5% 96.00 PRS 110.00 PRS 10,560.00
4 SCHOOL SHOE ART NO D-4 11*13 5% 96.00 PRS 115.00 PRS 11,040.00
5 SCHOOL SHOE ART NO D-4 1*3 5% 126.00 PRS 125.00 PRS 15,750.00
6 SCHOOL SHOE ART NO D-4 4*6 5% 144.00 PRS 135.00 PRS 19,440.00
85,770.00
Less : Discount -4.76 % -4,082.65
IGST 4,084.37
RO 0.28
Total 660.00 PRS Rs 85,772.00
"""

    purchase = parse_invoice_pdf_pages([page], "supplier.pdf", buyer_gstin).vouchers[0]

    assert (purchase.voucher_type, purchase.date.isoformat(), purchase.reference) == (
        "Purchase", "2026-10-26", "174",
    )
    assert purchase.party == "SINGLA PLASTICS" and purchase.gstin == supplier_gstin
    assert len(purchase.inventory) == 6
    assert [item.stock_item for item in purchase.inventory[:3]] == [
        "SCHOOL SHOE ART NO a-1 4*6",
        "SCHOOL SHOE ART NO a-1 7*8/7*9",
        "SCHOOL SHOE ART NO D-4 8*10 5%",
    ]
    assert purchase.invoice_total == Decimal("85772.00")
    assert purchase.errors == []


def test_pdf_invoice_parser_supports_service_invoice_tables():
    from app.domains.documents.parsers import _pdf_service_rows, parse_invoice_pdf_pages

    seller_gstin = "09CLVPD6093E1ZN"
    buyer_gstin = "06AAACH7467D2ZN"
    page = f"""Tax Invoice
Invoice Number :- UP17SA0126F00012 Invoice Date :- 17/10/2026
Legal Name : ATUL ENTERPRISES  Legal Name : HONDA MOTORCYCLE & SCOOTER INDIA PVT. LTD
GSTIN No : {seller_gstin} GSTIN No : {buyer_gstin}
Description of Service SAC Taxable Amount SGST CGST IGST Total Amount
Total Invoice Amount 1722.80
"""
    table = [
        ["Description of Service", "SAC", "Is Service", "Taxable Amount", "SGST/UTGST", None, "CGST", None, None, "IGST", None, "Total Amount"],
        [None, None, "Yes/No", None, "Rate%", "Amount", "Rate%", "Amount", None, "Rate%", "Amount", None],
        ["FSC CLAIM LABOUR COST FOR THE PERIOD 30/09/2026 TO 15/10/2026", "998729", "Yes", "1460.00", "", "0.00", "", "0.00", None, "18", "262.80", "1722.80"],
        ["Total Invoice Amount", None, None, None, None, None, None, None, None, None, None, "1722.80"],
    ]
    services = [_pdf_service_rows([table])]

    purchase = parse_invoice_pdf_pages(
        [page],
        "service.pdf",
        buyer_gstin,
        service_rows=services,
    ).vouchers[0]

    assert purchase.voucher_type == "Purchase" and purchase.party == "ATUL ENTERPRISES"
    assert purchase.date.isoformat() == "2026-10-17"
    assert purchase.invoice_total == Decimal("1722.80")
    assert [(line.ledger, line.amount, line.is_debit) for line in purchase.lines] == [
        ("Purchase Account", Decimal("1460.00"), True),
        ("Input IGST", Decimal("262.80"), True),
        ("ATUL ENTERPRISES", Decimal("1722.80"), False),
    ]
    assert purchase.inventory == [] and purchase.errors == []


def test_pdf_requires_ocr_when_page_has_large_scan_image_and_sparse_header_text(monkeypatch):
    from app.domains.documents.parsers import pdf_requires_ocr

    class Page:
        def __init__(self, text, images):
            self._text = text
            self.width = 600
            self.height = 800
            self.images = images

        def extract_text(self):
            return self._text

    class Pdf:
        def __init__(self, pages):
            self.pages = pages

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

    small_qr = [{"width": 80, "height": 80}]
    full_scan = [{"width": 550, "height": 700}]
    monkeypatch.setitem(
        sys.modules,
        "pdfplumber",
        SimpleNamespace(open=lambda _source: Pdf([Page("X" * 900, small_qr)])),
    )
    assert pdf_requires_ocr(b"%PDF") is False

    monkeypatch.setitem(
        sys.modules,
        "pdfplumber",
        SimpleNamespace(open=lambda _source: Pdf([Page("Page 1 of 3 Party: SALONI VNO:11554", full_scan)])),
    )
    assert pdf_requires_ocr(b"%PDF") is True


def test_pdf_invoice_parser_supports_box_qty_and_bill_to_columns():
    from app.domains.documents.parsers import parse_invoice_pdf_pages

    page = """TAX INVOICE ORIGINAL FOR RECIPIENT
           CROP STAR AGRO SOLUTION &
                                           Invoice No.       Invoice Date
           COMPANY                       CSUP/26-27/1398     30/11/2026
                                      Transport Name Sale Agent  E-way Bill No.
           GSTIN: 09AAVFC7603A1ZG
 BILL TO                              SHIP TO
 M/S GOSHWAMI KHAD BHANDAR            M/S GOSHWAMI KHAD BHANDAR
 GSTIN: 09BAYPG7812B1ZI Place of Supply: Uttar Pradesh
  S.NO.          ITEMS            HSN     BOX     QTY.    RATE    AMOUNT
   1    UPL TOTAL 160 GM X 10     38089390 5       50PCS  326.27   16,313.56
   2    INDOFILL M 45- 1 KG X20   38089290 10     200 PCS  322.03   64,406.78
                       CGST @9%        -   -          -       -     ₹ 7,264.83
                       SGST @9%        -   -          -       -     ₹ 7,264.83
                          TOTAL                      250             ₹ 95,250
                                                 Authorised Signatory For
                                             CROP STAR AGRO SOLUTION & COMPANY
"""
    voucher = parse_invoice_pdf_pages([page], "goshwami.jpg", "09BAYPG7812B1ZI").vouchers[0]
    assert voucher.errors == []
    assert (voucher.voucher_type, voucher.reference, voucher.date.isoformat()) == ("Purchase", "CSUP/26-27/1398", "2026-11-30")
    assert voucher.seller_name == "CROP STAR AGRO SOLUTION & COMPANY"
    assert voucher.buyer_name == "M/S GOSHWAMI KHAD BHANDAR"
    assert voucher.invoice_total == Decimal("95250.00")
    assert [(i.stock_item, i.hsn_code, i.quantity, i.amount) for i in voucher.inventory] == [
        ("UPL TOTAL 160 GM X 10", "38089390", Decimal("50"), Decimal("16313.56")),
        ("INDOFILL M 45- 1 KG X20", "38089290", Decimal("200"), Decimal("64406.78")),
    ]


def test_pdf_invoice_parser_supports_scanned_summary_and_textile_bill_ocr_layouts():
    from app.domains.documents.parsers import parse_invoice_pdf_pages

    summary_page = """S.N. COMPUTER
2ND FLOOR, SHAHI MARKET, GORAKHPUR, 273001
GST - 09BCWPT1106P1ZR & PAN NO - BCWPT1106P
TAX- Invoice-Summary
Invoice No. : 19
Invoice Date : 31-10-2026
BILL TO PARTY | OCTOBER 2026
ZEBION INFOTECH PVT: LTD.
GSTIN :-27AAACZ4389C1Z5
1 | Grand Total Payment (AB15) | | | 7500.00 | 18% | 1350.00 | 0% | 0.00 | 8850.00
Total Amount Excluding Tax 7500.00
Add : CGST 1350.00
Add : SGST 0.00
Total Amount Including Tax( Round Of) 8850.00
"""
    zebion = parse_invoice_pdf_pages([summary_page], "zebion.png", "09BCWPT1106P1ZR").vouchers[0]
    assert zebion.errors == []
    assert (zebion.voucher_type, zebion.reference, zebion.seller_name, zebion.buyer_name, zebion.invoice_total) == (
        "Sales", "19", "S.N. COMPUTER", "ZEBION INFOTECH PVT: LTD.", Decimal("8850.00"),
    )

    textile_p1 = """Page 1 of 3
HARI OM AGENCY
Party: SALONI FASHION VNO:11554
ANIL TEXTILE
GSTIN:24ADXPC8831D1ZH PAN NO.:ADXPC8831D
TAX INVOICE
Buyer: SALONI FASHION BILL NO. : 913
GSTIN: 09BZPPA6712A1ZN DATE : 24/10/26
STATION: KHALILABAAD -> (1690 km) HSN:540752
1 | MASALA MAGIE | 6*5 | 30 | 245.00 | 7350.00
2 | ROMEO | 6*5 | 30 | 220.00 | 6600.00
3 | BUMPER MELA | 6*6 | 36 | 230.00 | 8280.00
SUB TOTAL 96 22230.00
IGST @ 5.00% on Taxable Value 22, 230.00 = 1, 111.50
DUE DAYS:0 Invoice Value 23, 342.00
TERMS & CONDITIONS:- FOR ANIL TEXTILE
"""
    textile_p3 = """Page 3 of 3
KEJRIWAL SAREES
GSTIN:24AAUPA9617P2Z0 PAN NO.:AAUPA9617P
TAX INVOICE
Buyer: SALONI FASHION(KHALILABAD) BILL NO. : 21349/F
GSTIN: 09BZPPA6712A1ZN DATE : 02/11/26
STATION: KHALILABAD HSN:540752
1 HANGER CB NAMAMI ANIKA KS 12 0.00 720.00 8640.00
SUB TOTAL 12 0.00 8640.00
IGST @ 5.00% on Taxable Value 8, 640.00 = 432.00
DUE DAYS:45 Invoice Value 9, 072.00
TERMS & CONDITIONS:- FOR KEJRIWAL SAREES
"""
    vouchers = parse_invoice_pdf_pages([textile_p1, textile_p3], "salebill.pdf", "09BZPPA6712A1ZN").vouchers
    assert len(vouchers) == 2 and all(not v.errors for v in vouchers)
    assert (vouchers[0].reference, vouchers[0].seller_name, vouchers[0].buyer_name, vouchers[0].invoice_total) == (
        "913", "ANIL TEXTILE", "SALONI FASHION", Decimal("23342.00"),
    )
    assert all(item.hsn_code == "540752" for item in vouchers[0].inventory)
    assert (vouchers[1].reference, vouchers[1].seller_name, vouchers[1].buyer_name, vouchers[1].invoice_total) == (
        "21349/F", "KEJRIWAL SAREES", "SALONI FASHION(KHALILABAD)", Decimal("9072.00"),
    )


def test_pdf_invoice_parser_supports_service_invoice_from_ocr_text_without_tables():
    from app.domains.documents.parsers import parse_invoice_pdf_pages

    ocr_text = """Tax Invoice
Invoice Number :- UP17SA0126F00012 Invoice Date :- 17/10/2026
Legal Name : ATUL ENTERPRISES Legal Name : HONDA MOTORCYCLE & SCOOTER INDIA PVT. LTD
GSTIN No : 09CLVPD6093E1ZN GSTIN No : 06AAACH7467D2ZN
Description of Service SAC Is Service Taxable SGST/UTGST CGST IGST Total
FSC CLAIM LABOUR COST
FOR THE PERIOD 30/09/2026 998729 Yes 1460.00
                                            0.00         0.00  18   262.80  1722.80
Total Invoice Amount 1722.80
"""
    purchase = parse_invoice_pdf_pages([ocr_text], "service.jpg", "06AAACH7467D2ZN").vouchers[0]
    assert purchase.errors == []
    assert purchase.invoice_total == Decimal("1722.80")
    assert [(l.ledger, l.amount, l.is_debit) for l in purchase.lines] == [
        ("Purchase Account", Decimal("1460.00"), True),
        ("Input IGST", Decimal("262.80"), True),
        ("ATUL ENTERPRISES", Decimal("1722.80"), False),
    ]


def test_invoice_image_upload_supports_webp_and_requires_ocr(server, api, ws_url, org_id):
    ctx = ctx_for(server, api, ws_url, org_id)
    webp = b"RIFF\x24\x00\x00\x00WEBP" + b"\x00" * 32
    doc = upload(ctx, "bill.webp", webp).json()
    assert doc["kind"] == "invoice" and doc["content_type"] == "image/webp" and doc["ocr_required"] is True


def test_pdf_invoice_parser_supports_shiv_shankar_footwear_layout():
    from app.domains.documents.parsers import parse_invoice_pdf_pages

    page = """INVOICE
Invoice No. Dated
Shiv Shankar Trader
1 23-Nov-26
FLOOR NO.2 B.NO. DHIREN PARA BUILDING
GSTIN/UIN: 18BPVPG0370J1ZJ
Consignee (Ship to)
Bani Footware
GSTIN/UIN: 14CBNPP8491C2ZA
Buyer (Bill to)
Bani Footware
GSTIN/UIN: 14CBNPP8491C2ZA
Place of Supply : Manipur
1 SCHOOL SHOE 4*6 108 Pair 0.00 160.00 160.00 Pair 17,280.00
2 SCHOOL SHOE 64041990 7*8/7*9 90 PRS 0.00 185.00 185.00 PRS 16,650.00
3 SCHOOL SHOE 8*10 96 Pair 0.00 135.00 135.00 Pair 12,960.00
4 SCHOOL SHOE 11*13 96 Pair 0.00 140.00 140.00 Pair 13,440.00
5 SCHOOL SHOE 1*3 126 Pair 0.00 150.00 150.00 Pair 18,900.00
6 SCHOOL SHOE 64041990 Primary Batch 144 PRS 0.00 160.00 160.00 PRS 23,040.00
1,02,270.00
Less : Discount (-)4.76 % (-)4,868.05
IGST 5 % 4,870.00
ROUND OFF 0.05
Bill Details:
New Ref 1 1,02,272.00 Dr
Total 1,02,272.00
"""
    result = parse_invoice_pdf_pages([page], "bani23.pdf", "14CBNPP8491C2ZA", "Purchase")

    assert len(result.vouchers) == 1
    draft = result.vouchers[0]
    assert draft.errors == []
    assert (draft.reference, draft.date.isoformat(), draft.invoice_total) == (
        "1", "2026-11-23", Decimal("102272.00"),
    )
    assert [(item.stock_item, item.hsn_code, item.quantity, item.unit, item.amount) for item in draft.inventory] == [
        ("SCHOOL SHOE 4*6", "", Decimal("108"), "Pair", Decimal("17280.00")),
        ("SCHOOL SHOE 7*8/7*9", "64041990", Decimal("90"), "PRS", Decimal("16650.00")),
        ("SCHOOL SHOE 8*10", "", Decimal("96"), "Pair", Decimal("12960.00")),
        ("SCHOOL SHOE 11*13", "", Decimal("96"), "Pair", Decimal("13440.00")),
        ("SCHOOL SHOE 1*3", "", Decimal("126"), "Pair", Decimal("18900.00")),
        ("SCHOOL SHOE Primary Batch", "64041990", Decimal("144"), "PRS", Decimal("23040.00")),
    ]


def test_pdf_invoice_parser_supports_footwear_etax_and_sayeed_eway_skip():
    from app.domains.documents.parsers import parse_invoice_pdf_pages
    from app.domains.documents.storage import DocumentError

    lancer_p1 = """Version : 1.1 e-Tax Invoice Triplicate For Supplier
FOOTWEAR (KLICK) INDIA PVT. LTD.
Sales Depot: Khata no.-156, Bahadurgarh
GSTIN No. :06AAACF0016G1ZD PAN NO.:AAACF0016G
Invoice Serial Number :26-27/LCRI-05574
Invoice Date :02/11/26
Details Of Receiver (billed to) Details of Consignee (Shipped to)
SHIV SHANKAR TRADER -SENAPATI
GSTIN No. : 14BPVPG0370J1ZR, PAN No. :BPVPG0370J
EX-FACT TOTAL Disc Taxable Value IGST TAX
1 G-ADVENTURE-22/
1 BLK-DGR
6X9 M 64021990 1 16 1399 1399 744.00 11904.
00
.00 11904.00 0.00 0.00 0.00 0.00 5.00 595.20
2 G-SNEAKER-3/1
WHT-BLK
6X9 M 64021990 1 24 849 849 472.00 11328.
00
.00 11328.00 0.00 0.00 0.00 0.00 5.00 566.40
GRAND TOTAL 2 40 23232.00 .00 23232.00 0.00 0.00 1161.60
Gross Total 23232.00
Add IGST 1161.60
Add/ Less Round off 0.40
Invoice Total 24393.20
"""
    lancer_p2 = """Version : 1.1 e-Tax Invoice Triplicate For Supplier
FOOTWEAR (KLICK) INDIA PVT. LTD.
GSTIN No. :06AAACF0016G1ZD PAN NO.:AAACF0016G
Invoice Serial Number :26-27/LCRI-05574
Invoice Date :02/11/26
Details Of Receiver (billed to) Details of Consignee (Shipped to)
SHIV SHANKAR TRADER -SENAPATI
GSTIN No. : 14BPVPG0370J1ZR, PAN No. :BPVPG0370J
5% 23232.00 0.00 0.00 1161.60 1161.60
"""
    lancer_res = parse_invoice_pdf_pages([lancer_p1, lancer_p2], "lancer.pdf", "14BPVPG0370J1ZR").vouchers
    assert len(lancer_res) == 1
    lv = lancer_res[0]
    assert lv.errors == []
    assert (lv.reference, lv.seller_name, lv.buyer_name, lv.invoice_total) == (
        "26-27/LCRI-05574", "FOOTWEAR (KLICK) INDIA PVT. LTD.", "SHIV SHANKAR TRADER -SENAPATI", Decimal("24393.20"),
    )
    assert [(i.stock_item, i.hsn_code, i.quantity, i.unit, i.amount) for i in lv.inventory] == [
        ("G-ADVENTURE-22/1 BLK-DGR", "64021990", Decimal("16"), "PRS", Decimal("11904.00")),
        ("G-SNEAKER-3/1 WHT-BLK", "64021990", Decimal("24"), "PRS", Decimal("11328.00")),
    ]
    assert ("Round Off", Decimal("0.40"), False) in [(l.ledger, l.amount, l.is_debit) for l in lv.lines]

    sayeed_p1 = """Tax Invoice
Sayeed Textile
GSTIN/UIN: 19COWPS8111J1Z2
Buyer (Bill to)
Aman Garments
GSTIN/UIN: 09EUPPS1440P1ZQ
Invoice No.: ST/659/26-27
Dated: 6-Dec-26
1 Pant 620342 186.00 pcs 255.00 pcs 47,430.00
Output IGST @5% 5 % 2,371.50
Round Off 0.50
Total 186.00 pcs ₹ 49,802.00
Declaration
for Sayeed Textile
"""
    eway = """e-Way Bill
E-Way Bill No: 8617 8029 5817
Document No. ST/659/26-27
"""
    sayeed_p2 = """Tax Invoice
Sayeed Textile
GSTIN/UIN: 19COWPS8111J1Z2
Buyer (Bill to)
Aman Garments
GSTIN/UIN: 09EUPPS1440P1ZQ
Invoice No.: ST/676/26-27
Dated: 8-Dec-26
1 Pant 620342 374.00 pcs 255.00 pcs 95,370.00
Output IGST @5% 5 % 4,768.50
Less : Round Off (-)0.50
Total 374.00 pcs ₹ 1,00,138.00
Declaration
for Sayeed Textile
"""
    sayeed_res = parse_invoice_pdf_pages([sayeed_p1, eway, sayeed_p2], "sayeed.pdf", "09EUPPS1440P1ZQ").vouchers
    assert len(sayeed_res) == 2 and all(not v.errors for v in sayeed_res)
    assert [(v.reference, v.seller_name, v.invoice_total) for v in sayeed_res] == [
        ("ST/659/26-27", "Sayeed Textile", Decimal("49802.00")),
        ("ST/676/26-27", "Sayeed Textile", Decimal("100138.00")),
    ]

    eway_with_banner = """Portal Copy
e-Way Bill
E-Way Bill No: 8617 8029 5817
E-Way Bill Date: 08/12/2026 06:47 PM
Part - A
Document Type: Tax Invoice
GSTIN of Supplier 19COWPS8111J1Z2,SAYEED TEXTILE
Document No. ST/659/26-27
Part - B
"""
    with pytest.raises(DocumentError, match="Only e-Way Bill pages"):
        parse_invoice_pdf_pages([eway_with_banner], "eway-only.pdf", "09EUPPS1440P1ZQ")


def test_pdf_invoice_parser_supports_fertilizer_digitek_and_agrawal_einvoice_layouts():
    from app.domains.documents.parsers import parse_invoice_pdf_pages

    tibrewal_1 = """Customer Signature
BANK DETAILS :- Tibrewal Trading Company.
A/c 02842790000088 IFSC - HDFC0000284
TAX INVOICE                                    Orig/Dupl/Trip
Tibrewal Trading Company
(a div of Tibrewal Agencies P Ltd.)
B-1, Hari Om Nagar Colony, Civil Lines       Phone :- 0551-2333363
Dist: Gorakhpur - 273001                     Mobile :- 6386813124
Uttar Pradesh                                CIN:UP1109UP1993PTC015975
Dealers of Fertilizer, Pesticide, Seed & Cement   GST.No: 09AAACT8415D1ZG
Name & Address of Consignee/Buyer          Invoice No.     2174TTCFT     Date   18/11/2026
Goswami Khad Bhandr Sadanand1512819        Book No.        44
Sadanand                                   Challan No.                   Date
Mahadeva Bazar                             Order No.
Gorakhpur                                  Despatch From   UP53ET6687    Gorakhpur RH
09-Uttar Pradesh                           LR/GR No.                     Date
PAN BADPG1416J Mob. 8052154444,7905252737  Doc.Thr.
GSTIN 09BADPG1416J1ZY                      EWB/IRN         feccb37944966de390440743865d529fed06b46c690f3
S.N. | Description | HSN/SAC | Net Rate | Tax % | Quantity | Rate | Txbl Amt. | Amount
1 | UREA HURL 45Kg. | 31021000 | 255.00 | 5.00 | 200.000 BAG | 242.857 | 48571.43 | 48571.43
Bill Amount in words :                     Sub Total              200.000              48571.43
Rs. Fifty-one thousand Only                                       CGST+SGST %           2428.57
Tax   Sat   Txbl Amt.   Tax Amt.   Sat Amt.
5.00        48571.43    2428.57                                   Discount
                                                                  Round off                0.00
CGST 1214.29   SGST 1214.28                                       Bill Amount          51000.00
"""
    t1 = parse_invoice_pdf_pages([tibrewal_1], "t1.jpg", "09BADPG1416J1ZY").vouchers[0]
    assert not t1.errors
    assert t1.voucher_type == "Purchase"
    assert t1.reference == "2174TTCFT"
    assert t1.date == date(2026, 11, 18)
    assert t1.seller_name == "Tibrewal Trading Company"
    assert t1.seller_gstin == "09AAACT8415D1ZG"
    assert t1.buyer_name == "Goswami Khad Bhandr Sadanand1512819"
    assert t1.buyer_gstin == "09BADPG1416J1ZY"
    assert t1.invoice_total == Decimal("51000.00")
    assert len(t1.inventory) == 1
    assert (t1.inventory[0].stock_item, t1.inventory[0].hsn_code, t1.inventory[0].quantity, t1.inventory[0].unit, t1.inventory[0].gst_rate) == (
        "UREA HURL 45Kg.", "31021000", Decimal("200.000"), "BAG", Decimal("5.00")
    )
    assert [(line.ledger, line.amount, line.is_debit) for line in t1.lines if not line.is_party] == [
        ("Purchase Account", Decimal("48571.43"), True),
        ("Input CGST", Decimal("1214.29"), True),
        ("Input SGST", Decimal("1214.28"), True),
    ]

    tibrewal_2 = tibrewal_1.replace("2174TTCFT", "2284TTCFT").replace("18/11/2026", "25/11/2026").replace("UREA HURL 45Kg.", "UREA MATIX 45Kg.")
    t2 = parse_invoice_pdf_pages([tibrewal_2], "t2.jpg", "09BADPG1416J1ZY").vouchers[0]
    assert not t2.errors and t2.reference == "2284TTCFT" and t2.inventory[0].stock_item == "UREA MATIX 45Kg."

    tibrewal_2_real_ocr = """d    ~                              TAX INVOICE                                Orig/Dupl/Trlp
  =a                  ~ Tibrewal Trading Company
| Nl                      (a div of Tibrewal Agencies P Ltd.)
| B-1. Hark Om Nagar Colony. Civil Lines                          Phone :- 0551-2333363
Dist: Gorakhpur - 273001                            Mobile - 6386813124
| Uttar Pradesh                                   GIN:UP1109UP1993PTCO15075                      4
| Dealers of Fertilizer, Pesticide, Seed & Cement                     GST No: 09AAACT8415D12G                           2
| Name & Address of ConsigneeBuyer                        Invoice No.     2284TTCFT       Date 25/11/2026
Goswami Khad Bhandr Sadanand1512819                                  Book No               46
Sadanand                                     Challan No,                    Date
Mahadeva Bazar                                 Order No.
Gorakhpur                                                                                                           Despatch From           UP53BT3382                       Gorakhpur RH
00-Uttar Pradesh                                 LR/GR No.                    Date
PAN BADPG1416) Mob. 8052154444,7905252737                   Doc Thr.
GSTIN 09BADPG1416)12Y  Vv      LZ            EWB/IRN      ab809af4 1c030460874d55¢7a6112d3c6 1 44adcOe3b8e
76274684716c21cBebO
1 | UREA MATIX 45Kg.             31021000     255.00)        200.000 BAG     242.85    48571.43     48571.4
Bill Amount in words :                                                  Sub Total                              200.000                                                                48571.4
Rs. Fifty-one thousand Only                                                                                  CGST+SGST %                                  3                           2428.5
Tax Sat     Txbl Amt.    TaxAmt.  SatAmt.
5.00         48571.43     2428.57                   Discount
—    —       —                         Round off                              0.00
| COST 121420 SGST aZi428 ~~    Bill Amount                     51
"""
    t2_real = parse_invoice_pdf_pages([tibrewal_2_real_ocr], "2284_ocr.jpeg", "09BADPG1416J1ZY").vouchers[0]
    assert not t2_real.errors
    assert (t2_real.reference, t2_real.date, t2_real.seller_name, t2_real.buyer_name) == (
        "2284TTCFT", date(2026, 11, 25), "Tibrewal Trading Company", "Goswami Khad Bhandr Sadanand1512819",
    )
    assert (t2_real.seller_gstin, t2_real.buyer_gstin, t2_real.invoice_total) == (
        "09AAACT8415D1ZG", "09BADPG1416J1ZY", Decimal("51000.00"),
    )
    assert t2_real.inventory[0].amount == Decimal("48571.43") and t2_real.inventory[0].gst_rate == Decimal("5.00")
    assert [(line.ledger, line.amount, line.is_debit) for line in t2_real.lines if not line.is_party] == [
        ("Purchase Account", Decimal("48571.43"), True),
        ("Input CGST", Decimal("1214.29"), True),
        ("Input SGST", Decimal("1214.28"), True),
    ]

    agrawal = """Customer Signature
Digitek Softwares - 9839458658
TAX INVOICE              (DUPLICATE FOR TRANSPORTER)        e-Invoice
IRN : 4a36ef3ce5068c43320a7baacc5565a03d24027d6cbb8-
      58adfe5229ce667ff8c
Ack No. : 142621923263492
Ack Date : 28-Nov-26
AGRAWAL FERTILIZERS                    Invoice No.     e-Way Bill No.   Dated
3rd Floor, Gallent Landmark, Bank Road 841/AF/G        431803667761     28-Nov-26
Gorakhpur
GSTIN/UIN : 09AACHP1748N1ZP
State Name : Uttar Pradesh, Code : 09
Contact : +91-99355270105
Consignee (Ship to)
Goswami Khad Bhandar
Bhadarkhas Mahadeva Bazar, Khajni Gorakhpur-273211
GSTIN/UIN : 09BADPG1416J1ZY
State Name : Uttar Pradesh, Code : 09
Buyer (Bill to)
Goswami Khad Bhandar
Bhadarkhas Mahadeva Bazar, Khajni Gorakhpur-273211
GSTIN/UIN : 09BADPG1416J1ZY
Sl No. | Description of Goods | HSN/SAC | Quantity | Rate (Incl. of Tax) | Rate | per | Amount
1 | DAP NFL | 31053000 | 100.00 BAG | 1,330.000 | 1,266.667 | BAG | 1, 26,666.700
                                       CGST                         3,166.668
                                       SGST                         3,166.668
Less :       Roudoff                                                (-)0.036
             Total                     100.00 BAG                   ₹ 1,33,000.000
HSN/SAC    Taxable Value   CGST Rate   Amount     SGST/UTGST Rate   Amount     Total Tax Amount
31053000   1,26,666.700    2.50%       3,166.668  2.50%             3,166.668  6,333.336
Total      1,26,666.700                3,166.668                    3,166.668  6,333.336
for AGRAWAL FERTILIZER
"""
    a1 = parse_invoice_pdf_pages([agrawal], "agrawal.jpg", "09BADPG1416J1ZY").vouchers[0]
    assert not a1.errors
    assert a1.voucher_type == "Purchase"
    assert a1.reference == "841/AF/G"
    assert a1.date == date(2026, 11, 28)
    assert a1.seller_name == "AGRAWAL FERTILIZERS"
    assert a1.seller_gstin == "09AACHP1748N1ZP"
    assert a1.buyer_name == "Goswami Khad Bhandar"
    assert a1.buyer_gstin == "09BADPG1416J1ZY"
    assert a1.invoice_total == Decimal("133000.00")
    assert len(a1.inventory) == 1
    assert (a1.inventory[0].stock_item, a1.inventory[0].hsn_code, a1.inventory[0].quantity, a1.inventory[0].unit, a1.inventory[0].amount) == (
        "DAP NFL", "31053000", Decimal("100.00"), "BAG", Decimal("126666.70")
    )
    assert [(line.ledger, line.amount, line.is_debit) for line in a1.lines if not line.is_party] == [
        ("Purchase Account", Decimal("126666.70"), True),
        ("Input CGST", Decimal("3166.67"), True),
        ("Input SGST", Decimal("3166.67"), True),
        ("Round Off", Decimal("0.04"), False),
    ]

    agrawal_real_ocr = """TAX INVOICE          (DUPLICATE FOR TRANSPORTER)             e-invoice
AGRAWAL FERTILIZERS                                     invoice No       o-Way Bill No. [Dated
3rd Floor, a Landmark, Bank Road                  B41/AFIG       431803667761 | 28-Nov-26
Gorakhpul                                      Dellvary Note
GSTIN/UIN: 09AACHP1748N1ZP
ar lon, es)            Reference No. & Date.      Other References |
Potrero Khad Bhandar                                                                                                                                       |
adarkhas Mahadeva Bazar, Khajni Gorakhpur-273211 5                                                               1
GSTINUIN  : 09BADPG1416J12Y odie dia
State Name      : Uttar Pradesh, Code : 09                                                          —1
veld             CEI
Goswami Khad Bhandar
Bhadarkhas Mahadeva Bazar, Khajni Gorakhpur-273211 Motor Vehicle No
GSTIN/UIN      : 09BADPG1416J1ZY                                  UP15CT1332           |
State Name        : Uttar Pradesh, Code : 09             Terms of Delivery                                                  |
Description of Goods                       HSN/SAC | Quantity         Rate            Rate        per         Amount
DAPNFL [31053000 |100.00 BAG| 1.330.000] 1,266.667          1,26,666.700
2                   cGST|                                                              3,166.668
SGST                                                                 3,166.668
Less:                                           Roudoff                                                                                                (-)0.036
Tw  [mwee[__ | | [e100
Amount Chargeable (in words)                                                                                     E 8 OE
INR One Lakh Thirty Three Thousand Only
"""
    a1_real = parse_invoice_pdf_pages([agrawal_real_ocr], "agrawal_ocr.jpeg", "09BADPG1416J1ZY").vouchers[0]
    assert not a1_real.errors
    assert (a1_real.reference, a1_real.date, a1_real.seller_name, a1_real.buyer_name) == (
        "B41/AFIG", date(2026, 11, 28), "AGRAWAL FERTILIZERS", "Goswami Khad Bhandar",
    )
    assert (a1_real.seller_gstin, a1_real.buyer_gstin, a1_real.invoice_total) == (
        "09AACHP1748N1ZP", "09BADPG1416J1ZY", Decimal("133000.00"),
    )
    assert a1_real.inventory[0].stock_item == "DAPNFL" and a1_real.inventory[0].amount == Decimal("126666.70")
    assert [(line.ledger, line.amount, line.is_debit) for line in a1_real.lines if not line.is_party] == [
        ("Purchase Account", Decimal("126666.70"), True),
        ("Input CGST", Decimal("3166.67"), True),
        ("Input SGST", Decimal("3166.67"), True),
        ("Round Off", Decimal("0.04"), False),
    ]


def test_gstr_2b_csv_with_instructions_summary_and_rcm_rows_is_supported():
    from app.domains.documents.parsers import parse_sheet

    readme_rows = "\n".join(f"B2B,Desc,Field{i},Instruction {i}" for i in range(120))
    csv_text = (
        "Goods and Services Tax  - GSTR-2B,,,\n"
        "Tax Period,,November,\n"
        "GSTR-2B Data Entry Instructions,,,\n"
        "Worksheet Name,GSTR-2B Table Reference,Field Name,Instructions\n"
        f"{readme_rows}\n"
        "FORM SUMMARY - ITC Available,,,,,,,\n"
        "I,All other ITC,4(A)(5),31053.97,0,0,0,Note\n"
        "FORM SUMMARY - ITC Rejected,,,,,,,\n"
        ",ISD - Credit notes (Amendment),NA,0,0,0,0,\n"
        "Goods and Services Tax  - GSTR-2B,,,,,,,,,,,,,,,,,,,,\n"
        ",,,,,,,,,,,,,,,,,,,,\n"
        "Taxable inward supplies received from registered persons,,,,,,,,,,,,,,,,,,,,\n"
        "GSTIN of supplier,Trade/Legal name,Invoice Details,,,,Place of supply,Supply Attract Reverse Charge,Taxable Value (₹),Tax Amount,,,,GSTR-1/1A/IFF/GSTR-5 Period,GSTR-1/1A/IFF/GSTR-5 Filing Date,ITC Availability,Reason,Applicable % of Tax Rate,Source,IRN,IRN Date\n"
        ",,Invoice number,Invoice type,Invoice Date,Invoice Value(₹),,,,Integrated Tax(₹),Central Tax(₹),State/UT Tax(₹),Cess(₹),,,,,,,,\n"
        "18BKUPB8914K1ZJ,MAA DURGA ROADLINES,1322,Regular,15/10/2026,6400,Manipur,Yes,6400,320,0,0,0,Oct'26,20/11/2026,Yes,,100%,,,\n"
        "18AAUFG4367L1ZK,GEEBEE FOAM INDUSTRIES,GFI/26-27/2557,Regular,27/11/2026,203576,Manipur,No,172522.09,31053.97,0,0,0,Nov'26,09/12/2026,Yes,,100%,E-Invoice,abc,27/11/2026\n"
        ",,,,,,,,,,,,,,,,,,,,\n"
        ",,,,,253031,,,221977.09,33526.72,,,,,,,,,,,\n"
        ",,,,,,,,22197.709000000003,,,,,,,,,,,,\n"
        "Goods and Services Tax  - GSTR-2B,,,,,,,,,,,,,,,,,,\n"
        "ITC Rejected for taxable inward supplies received from registered persons,,,,,,,,,,,,,,,,,,\n"
        "GSTIN of supplier,Trade/Legal name,Invoice Details,,,,Place of supply,Taxable Value (₹),Tax Amount,,,,Remarks,GSTR-1/1A/IFF/GSTR-5 Period,GSTR-1/1A/IFF/GSTR-5 Filing Date,Applicable % of Tax Rate,Source,IRN,IRN Date\n"
        ",,Invoice number,Invoice type,Invoice Date,Invoice Value(₹),,,Integrated Tax(₹),Central Tax(₹),State/UT Tax(₹),Cess(₹),,,,,,,\n"
        "18BADREJ1234A1Z5,REJECTED PARTY,REJ-1,Regular,15/10/2026,1180,Manipur,1000,180,0,0,0,Rejected,,,,,\n"
    )
    parsed = parse_sheet(csv_text.encode("utf-8"), "GSTR-2B.csv", None, "2b", import_gst_return=True)
    assert [(v.reference, v.errors) for v in parsed.vouchers] == [("1322", []), ("GFI/26-27/2557", [])]
    rcm, b2b = parsed.vouchers
    assert (rcm.reference, rcm.party, rcm.date, rcm.invoice_total) == ("1322", "MAA DURGA ROADLINES", date(2026, 10, 15), Decimal("6400.00"))
    assert [(l.ledger, l.amount, l.is_debit) for l in rcm.lines] == [
        ("Purchase Account", Decimal("6400.00"), True),
        ("MAA DURGA ROADLINES", Decimal("6400.00"), False),
    ]
    assert (b2b.reference, b2b.party, b2b.date, b2b.invoice_total) == ("GFI/26-27/2557", "GEEBEE FOAM INDUSTRIES", date(2026, 11, 27), Decimal("203576.00"))
    assert [(l.ledger, l.amount, l.is_debit) for l in b2b.lines] == [
        ("Purchase Account", Decimal("172522.09"), True),
        ("Input IGST", Decimal("31053.97"), True),
        ("Round Off", Decimal("0.06"), False),
        ("GEEBEE FOAM INDUSTRIES", Decimal("203576.00"), False),
    ]
    assert any("Reverse-charge (RCM)" in w for w in parsed.warnings)
    assert any("Non-invoice GST sections were skipped" in w for w in parsed.warnings)


def test_pdf_invoice_parser_requires_direction_when_company_gstin_does_not_match():
    from app.domains.documents.parsers import parse_invoice_pdf_pages

    page = """GSTIN : 23AFIFS0964A1ZB
TAX INVOICE
SHREE SHARDA GARMENTS
Invoice No. : 2607
Dated : 23-11-2026
Billed to :
TEZAS GARMENTS
GSTIN / UIN : 09CGCPJ8826R1ZJ
S.N. Description of Goods  HSN/SAC Qty. Unit List Price Discount Price Amount
1. SALWAR SUIT 620429 1.00 Pcs. 100.00 0.00 % 100.00 100.00
Grand Total 1.00 Pcs. Rs 100.00
"""
    draft = parse_invoice_pdf_pages([page], "test", "27AAECS1234F1Z5").vouchers[0]
    assert any("Choose Sales or Purchase" in error for error in draft.errors)
    chosen = parse_invoice_pdf_pages([page], "test", "27AAECS1234F1Z5", "Sales").vouchers[0]
    assert chosen.voucher_type == "Sales" and not any("Choose Sales or Purchase" in error for error in chosen.errors)


def test_pdf_invoice_parser_explains_scanned_pdf_limitation():
    from app.domains.documents.parsers import parse_invoice_pdf_pages
    from app.domains.documents.storage import DocumentError

    with pytest.raises(DocumentError, match="Scanned or image-only PDFs"):
        parse_invoice_pdf_pages([""], "test")


def test_scanned_invoice_ocr_pages_can_be_reviewed_then_previewed_page_by_page(server, api, ws_url, org_id):
    ctx = ctx_for(server, api, ws_url, org_id)
    document = upload(ctx, "scan.pdf", PDF).json()
    assert document["ocr_ready"] is False
    assert document["ocr_required"] is True
    first_page = """GSTIN : 23AFIFS0964A1ZB
TAX INVOICE
SHREE SHARDA GARMENTS
Invoice No. : 2607
Dated : 23-11-2026
Place of Supply : Uttar Pradesh (09)
Billed to :
TEZAS GARMENTS
GSTIN / UIN : 09CGCPJ8826R1ZJ
S.N. Description of Goods HSN/SAC Qty. Unit List Price Discount Price Amount
"""
    second_page = """1. SALWAR SUIT 620429 1.00 Pcs. 100.00 0.00 % 100.00 100.00
Grand Total 1.00 Pcs. Rs 100.00
"""

    before_ocr, _ = ctx.call("GET", f"/documents/{document['id']}/import/preview")
    assert before_ocr.status_code == 422

    saved, _ = ctx.call("PUT", f"/documents/{document['id']}/import/ocr", json={"pages": [first_page, second_page]})
    assert saved.status_code == 200, saved.text
    assert "ocr_pages" not in saved.json()["meta"]
    assert saved.json()["ocr_ready"] is True

    preview, _ = ctx.call("GET", f"/documents/{document['id']}/import/preview", params={"voucher_type": "Purchase"})
    assert preview.status_code == 200, preview.text
    result = preview.json()
    assert result["valid_count"] == 1
    assert result["vouchers"][0]["reference"] == "2607"
    assert result["vouchers"][0]["inventory"][0]["stock_item"] == "SALWAR SUIT"
    assert result["warnings"] == []

    voucher = result["vouchers"][0]
    edit_fields = (
        "index", "voucher_type", "date", "reference", "narration", "party", "supplier_reference",
        "gstin", "place_of_supply", "invoice_total", "lines", "inventory",
    )
    voucher_edit = {field: voucher[field] for field in edit_fields}
    voucher_edit["reference"] = "EDIT-2607"
    voucher_edit["narration"] = "Corrected invoice details"
    edited_preview, _ = ctx.call(
        "POST",
        f"/documents/{document['id']}/import/preview",
        json={"voucher_type": "Purchase", "vouchers": [voucher_edit]},
    )
    assert edited_preview.status_code == 200, edited_preview.text
    assert edited_preview.json()["vouchers"][0]["reference"] == "EDIT-2607"
    assert edited_preview.json()["vouchers"][0]["narration"] == "Corrected invoice details"

    voucher_edit["lines"][0]["amount"] = "101.00"
    unbalanced_preview, _ = ctx.call(
        "POST",
        f"/documents/{document['id']}/import/preview",
        json={"voucher_type": "Purchase", "vouchers": [voucher_edit]},
    )
    assert unbalanced_preview.status_code == 200
    assert any("does not equal credit" in error for error in unbalanced_preview.json()["vouchers"][0]["errors"])

    invalid, _ = ctx.call("PUT", f"/documents/{document['id']}/import/ocr", json={"pages": ["  "]})
    assert invalid.status_code == 422

    image = upload(ctx, "scan.png", PNG).json()
    assert image["ocr_required"] is True
    image_saved, _ = ctx.call("PUT", f"/documents/{image['id']}/import/ocr", json={"pages": [first_page, second_page]})
    assert image_saved.status_code == 200
    image_preview, _ = ctx.call("GET", f"/documents/{image['id']}/import/preview", params={"voucher_type": "Purchase"})
    assert image_preview.status_code == 200 and image_preview.json()["valid_count"] == 1


# ------------------------------------------------------------------ Excel / CSV import

def make_xlsx(rows) -> bytes:
    from openpyxl import Workbook
    wb = Workbook()
    ws = wb.active
    for r in rows:
        ws.append(r)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


HEADER = ["Date", "Voucher Type", "Voucher No", "Ledger", "Debit", "Credit", "Narration"]


def test_xlsx_preview_groups_rows_into_vouchers_and_validates(server, api, ws_url, org_id):
    ctx = ctx_for(server, api, ws_url, org_id)
    rows = [HEADER,
            [date(2026, 11, 5), "Journal", "J1", "Rent", 100.10, None, "Office rent"], [date(2026, 11, 5), "Journal", "J1", "Cash", None, 100.10, None],
            ["06-11-2026", "Journal", "J2", "Rent", "1,000.50", None, None], ["06-11-2026", "Journal", "J2", "Cash", None, "1,000.50", None],
            ["07-11-2026", "Journal", "J3", "Rent", 5, None, None], ["07-11-2026", "Journal", "J3", "Cash", None, 4, None],
            ["not a date", "Journal", "J4", "Rent", 5, None, None], ["not a date", "Journal", "J4", "Cash", None, 5, None]]
    doc = upload(ctx, "books.xlsx", make_xlsx(rows)).json()
    assert doc["kind"] == "excel"
    p = ctx.call("GET", f"/documents/{doc['id']}/import/preview")[0].json()
    assert [v["reference"] for v in p["vouchers"]] == ["J1", "J2", "J3", "J4"] and p["valid_count"] == 2 and p["error_count"] == 2
    assert p["vouchers"][0]["total"] == "100.10" and p["vouchers"][0]["narration"] == "Office rent" and p["vouchers"][0]["date"] == "2026-11-05"
    assert p["vouchers"][1]["total"] == "1000.50" and p["vouchers"][1]["date"] == "2026-11-06"                       # day-first text dates, thousands separators
    assert any("does not equal" in e for e in p["vouchers"][2]["errors"]) and any("Date" in e for e in p["vouchers"][3]["errors"])


def test_gst_excel_upload_previews_as_purchase_vouchers(server, api, ws_url, org_id):
    from openpyxl import Workbook

    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "B2B"
    sheet.append(["Supplier Name", "Supplier GSTIN", "Invoice No", "Invoice Date", "Invoice Value",
                  "Taxable Value", "IGST", "CGST", "SGST"])
    sheet.append(["Alpha Supplies", "27ABCDE1234F1Z5", "INV-1", date(2026, 11, 1), 1180, 1000, 180, 0, 0])
    content = io.BytesIO()
    workbook.save(content)

    ctx = ctx_for(server, api, ws_url, org_id)
    document = upload(ctx, "gstr-2b.xlsx", content.getvalue(), kind="invoice").json()
    assert document["kind"] == "invoice"
    assert ctx.call("GET", "/documents", params={"kind": "invoice"})[0].json()["total"] == 1
    preview = ctx.call("GET", f"/documents/{document['id']}/import/preview")[0].json()
    assert preview["valid_count"] == 1
    assert preview["vouchers"][0]["voucher_type"] == "Purchase"
    assert preview["vouchers"][0]["reference"] == "INV-1"
    assert preview["vouchers"][0]["total"] == "1180.00"

    generic_document = upload(ctx, "gstr-2b-generic.xlsx", content.getvalue()).json()
    generic_preview, _ = ctx.call("GET", f"/documents/{generic_document['id']}/import/preview")
    assert generic_preview.status_code == 422


def test_gst_sales_csv_upload_previews_as_sales_vouchers(server, api, ws_url, org_id):
    import csv

    ctx = ctx_for(server, api, ws_url, org_id)
    header = [
        "Invoice No", "Invoice Date", "Invoice Value", "Amount - Integrated Tax",
        "Amount - Central Tax", "Amount - State/UT Tax", "Amount - Cess", "Place of Supply",
        "GSTIN of Recipient", "Outlet Name", "Taxable",
    ]
    row = [
        "SALE-1", "07-11-2026", "1180.00", "180", "0", "0", "0", "Maharashtra",
        "27ABCDE1234F1Z5", "Alpha Retail", "1000",
    ]
    content = io.StringIO(newline="")
    writer = csv.writer(content)
    writer.writerow(header)
    writer.writerow(row)

    response = upload(ctx, "SAP_R1.csv", content.getvalue().encode("utf-8"), kind="invoice")
    assert response.status_code == 201, response.text
    document = response.json()
    assert document["kind"] == "invoice"
    preview_response, _ = ctx.call("GET", f"/documents/{document['id']}/import/preview")
    assert preview_response.status_code == 200, preview_response.text
    preview = preview_response.json()
    assert preview["valid_count"] == 1
    assert preview["vouchers"][0]["voucher_type"] == "Sales"
    assert preview["vouchers"][0]["reference"] == "SALE-1"
    assert preview["vouchers"][0]["party"] == "Alpha Retail"
    assert preview["vouchers"][0]["gstin"] == "27ABCDE1234F1Z5"
    assert preview["vouchers"][0]["total"] == "1180.00"

    empty_response = upload(ctx, "SAP_R1_empty.csv", content.getvalue().splitlines()[0].encode("utf-8"), kind="invoice")
    assert empty_response.status_code == 201, empty_response.text
    empty_preview, _ = ctx.call("GET", f"/documents/{empty_response.json()['id']}/import/preview")
    assert empty_preview.status_code == 200
    assert empty_preview.json()["vouchers"] == []
    assert any("No invoice rows" in warning for warning in empty_preview.json()["warnings"])


def test_gst_summary_html_xls_upload_is_not_mistaken_for_invoice_detail(server, api, ws_url, org_id):
    ctx = ctx_for(server, api, ws_url, org_id)
    content = b"""<html><body><table>
    <tr><th>Particulars</th><th>No. of vouchers</th><th>Taxable Value</th><th>Integrated Tax</th><th>Central Tax</th><th>State Tax</th><th>Cess</th><th>Tax Amount</th><th>Invoice Amount</th></tr>
    <tr><td>B2B Invoices - 4A, 4B, 4C, 6B, 6C</td><td></td><td></td><td></td><td></td><td></td><td></td><td></td><td></td></tr>
    <tr><td>Taxable Sales</td><td>1</td><td>8644.07</td><td>0.00</td><td>777.97</td><td>777.97</td><td>0.00</td><td>1555.93</td><td>10200.00</td></tr>
    </table></body></html>"""
    response = upload(ctx, "GSTR-1 Summary.xls", content, kind="invoice")
    assert response.status_code == 201, response.text
    preview_response, _ = ctx.call("GET", f"/documents/{response.json()['id']}/import/preview")
    assert preview_response.status_code == 200
    preview = preview_response.json()
    assert preview["vouchers"] == []
    assert any("not invoice-level details" in warning for warning in preview["warnings"])


def test_legacy_xls_upload_is_inferred_as_excel(server, api, ws_url, org_id):
    ctx = ctx_for(server, api, ws_url, org_id)
    signature = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
    response = upload(ctx, "gstr-2a.xls", signature + b"x" * 24)
    assert response.status_code == 201, response.text
    assert response.json()["kind"] == "excel"


def test_invoice_upload_accepts_legacy_xls_documents(server, api, ws_url, org_id):
    ctx = ctx_for(server, api, ws_url, org_id)
    signature = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
    response = upload(ctx, "gstr-2a.xls", signature + b"x" * 24, kind="invoice")
    assert response.status_code == 201, response.text
    assert response.json()["kind"] == "invoice"


def test_tax_invoice_form_workbook_parses_sales_and_multiple_business_purchase_sections():
    from app.domains.documents.parsers import parse_sheet

    def row(**cells):
        values = [None] * 17
        for column, value in cells.items():
            values[ord(column) - ord("A")] = value
        return values

    header = row(A="Name and address of", C="GSTIN", D="Taxinvoice No.", E="Date of Tax", G="HSN CODE",
                 H="Quantity / Measure", I="Taxable value of goods", J="Amount IGST", K="Amount CGST",
                 L="Amount SGST", M="Total amount of taxinvoice")
    rows = [
        row(D="M/S FAIZAN TRADING"), row(A="(ii) GSTIN", B="09DHEPA2215K1ZM"),
        row(F="SALE"), header,
        row(A="U.P", C="B2C", D=40, E=date(2026, 10, 3), G=6111, H=592, I=24160, J=0, K=604, L=604, M=25368),
        row(A="BIHAR", C="B2C", D=41, E=date(2026, 10, 10), G=6111, H=660, I=25800, J=1290, K=0, L=0, M=27090),
        row(A="U.P", C="B2C", D=42, E=date(2026, 10, 17), G=6111, H=478, I=23900, J=0, K=597.5, L=597.5, M=25095),
        row(A="BIHAR", C="B2C", D=43, E=date(2026, 10, 22), G=6111, H=3600, I=34800, J=1740, K=0, L=0, M=36540),
        row(A="UP", C="B2C", D=44, E=date(2026, 10, 23), G=6111, H=476, I=23800, J=0, K=595, L=595, M=24990),
        row(D="M/S Rijavan And Sons"), row(A="(ii) TIN", C="09BTPPR6399A1ZZ"),
        row(F="PURCHASE"), header,
        row(A="SHIVANSHI KNITWEARS", C="03BDZPG1514L1ZF", D="TI/26-27/118", E=date(2026, 10, 13),
            I=42840, J=2142, K=0, L=0, M=44982),
        row(A="KINGWAY KNITWEAR", C="03ANZPK6435B1ZY", D="TI/456", E=date(2026, 10, 19),
            I=41040, J=2052, K=0, L=0, M=43092),
        row(A="KINGWAY KNITWEAR", C="03ANZPK6435B1ZY", D="TI/462", E=date(2026, 10, 21),
            I=45600, J=2280, K=0, L=0, M=47880),
        row(A="SHIVANSHI KNITWEARS", C="03BDZPG1514L1ZF", D="TI/26-27/134", E=date(2026, 10, 26),
            I=44160, J=2208, K=0, L=0, M=46368),
        row(A="SK NEERU GARMENTS", C="03AAXPR4985J1ZS", D="2724", E=date(2026, 10, 28),
            I=43200, J=2160, K=0, L=0, M=45360),
        row(A="SK NEERU GARMENTS", C="03AAXPR4985J1ZS", D="2734", E=date(2026, 10, 29),
            I=43200, J=2160, K=0, L=0, M=45360),
        row(A="SK NEERU GARMENTS", C="03AAXPR4985J1ZS", D="2739", E=date(2026, 10, 30),
            I=45000, J=2250, K=0, L=0, M=47250),
    ]
    content = make_xlsx(rows)
    parsed = parse_sheet(content, "state-tax-return.xlsx", None, "test")
    assert len(parsed.vouchers) == 12
    assert any("Rows with different invoice numbers remain separate." in warning for warning in parsed.warnings)
    sales = parsed.vouchers[:5]
    purchases = parsed.vouchers[5:]
    assert [draft.reference for draft in sales] == ["40", "41", "42", "43", "44"]
    assert [draft.date for draft in sales] == [
        date(2026, 10, 3), date(2026, 10, 10), date(2026, 10, 17), date(2026, 10, 22), date(2026, 10, 23)
    ]
    assert [draft.credit for draft in sales] == [
        Decimal("25368.00"), Decimal("27090.00"), Decimal("25095.00"), Decimal("36540.00"), Decimal("24990.00")
    ]
    assert all(draft.voucher_type == "Sales" and draft.source_company_name == "M/S FAIZAN TRADING" for draft in sales)
    assert all(draft.requires_party_ledger and draft.errors for draft in sales)
    assert [draft.reference for draft in purchases] == [
        "TI/26-27/118", "TI/456", "TI/462", "TI/26-27/134", "2724", "2734", "2739"
    ]
    assert all(draft.voucher_type == "Purchase" and draft.source_company_name == "M/S Rijavan And Sons" for draft in purchases)
    assert [draft.debit for draft in purchases] == [
        Decimal("44982.00"), Decimal("43092.00"), Decimal("47880.00"), Decimal("46368.00"),
        Decimal("45360.00"), Decimal("45360.00"), Decimal("47250.00")
    ]
    sale = sales[0]
    purchase = purchases[0]
    assert (sale.voucher_type, sale.reference, sale.source_company_name, sale.source_company_gstin) == (
        "Sales", "40", "M/S FAIZAN TRADING", "09DHEPA2215K1ZM"
    )
    assert (purchase.voucher_type, purchase.reference, purchase.party, purchase.source_company_name) == (
        "Purchase", "TI/26-27/118", "SHIVANSHI KNITWEARS", "M/S Rijavan And Sons"
    )
    assert purchase.debit == purchase.credit == Decimal("44982.00")
    assert purchase.inventory == []
    checked = parse_sheet(content, "state-tax-return.xlsx", None, "test", "Cash")
    assert len(checked.vouchers) == 12
    assert all(not draft.errors for draft in checked.vouchers)


def test_gst_2b_workbook_imports_purchase_invoices_and_avoids_itemwise_duplicates():
    from openpyxl import Workbook
    from app.domains.documents.parsers import parse_sheet

    workbook = Workbook()
    invoices = workbook.active
    invoices.title = "B2B Invoices"
    invoices.append(["Supplier Name", "Supplier GSTIN", "Invoice No", "Invoice Date", "Invoice Value",
                     "Taxable Value", "IGST", "CGST", "SGST", "CESS", "POS"])
    invoices.append(["Alpha Supplies", "27ABCDE1234F1Z5", "INV-1", date(2026, 11, 1),
                     1180, 1000, 180, 0, 0, 0, "Maharashtra"])
    invoices.append(["Beta Stores", "29ABCDE1234F1Z2", "INV-2", date(2026, 11, 2),
                     238, 200, 0, 18, 18, 2, "Karnataka"])

    itemized = workbook.create_sheet("B2B Itemwise")
    itemized.append(["Supplier Name", "Supplier GSTIN", "Invoice No", "Invoice Date", "Invoice Value",
                     "Taxable Value", "IGST", "CGST", "SGST", "CESS", "POS"])
    itemized.append(["Alpha Supplies", "27ABCDE1234F1Z5", "INV-1", date(2026, 11, 1),
                     1180, 1000, 180, 0, 0, 0, "Maharashtra"])

    notes = workbook.create_sheet("Credit Debit Notes")
    notes.append(["Supplier Name", "Supplier GSTIN", "Note No", "Note Date", "Taxable Value", "IGST"])
    notes.append(["Alpha Supplies", "27ABCDE1234F1Z5", "CN-1", date(2026, 11, 3), 50, 9])

    content = io.BytesIO()
    workbook.save(content)
    parsed = parse_sheet(content.getvalue(), "gstr-2b.xlsx", None, "test", import_gst_return=True)

    assert len(parsed.vouchers) == 2
    assert [draft.reference for draft in parsed.vouchers] == ["INV-1", "INV-2"]
    assert all(draft.voucher_type == "Purchase" and not draft.errors for draft in parsed.vouchers)
    assert [draft.party for draft in parsed.vouchers] == ["Alpha Supplies", "Beta Stores"]
    assert [draft.debit for draft in parsed.vouchers] == [Decimal("1180.00"), Decimal("238.00")]
    assert [draft.credit for draft in parsed.vouchers] == [Decimal("1180.00"), Decimal("238.00")]
    assert {line.ledger for line in parsed.vouchers[1].lines} >= {
        "Purchase Account", "Input CGST", "Input SGST", "Input CESS", "Beta Stores",
    }
    assert any("Credit/debit notes" in warning for warning in parsed.warnings)
    assert any("Item-wise tabs were skipped" in warning for warning in parsed.warnings)


def test_gst_workbook_splits_combined_cgst_sgst_and_flags_unrepresentable_amounts():
    from openpyxl import Workbook
    from app.domains.documents.parsers import parse_sheet

    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "B2B"
    sheet.append(["Supplier Name", "GSTIN", "Invoice Number", "Invoice Date", "Invoice Value",
                  "Taxable Value", "CGST + SGST", "POS"])
    sheet.append(["Gamma Services", "27ABCDE1234F1Z5", "INV-3", date(2026, 11, 4), 118, 100, 18, "Maharashtra"])
    sheet.append(["Delta Services", "27ABCDE1234F1Z6", "INV-4", date(2026, 11, 5), 100.01, 100, 0.01, "Maharashtra"])

    content = io.BytesIO()
    workbook.save(content)
    parsed = parse_sheet(content.getvalue(), "gst-2a.xlsx", None, "test", import_gst_return=True)

    assert len(parsed.vouchers) == 2
    assert not parsed.vouchers[0].errors
    assert [(line.ledger, line.amount) for line in parsed.vouchers[0].lines if line.ledger in {"Input CGST", "Input SGST"}] == [
        ("Input CGST", Decimal("9.00")), ("Input SGST", Decimal("9.00"))
    ]
    assert any("cannot be split evenly" in error for error in parsed.vouchers[1].errors)


def test_gst_portal_multilevel_invoice_headers_are_combined():
    from openpyxl import Workbook
    from app.domains.documents.parsers import parse_sheet

    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "B2B"
    sheet.append(["GSTIN of supplier", "Trade/Legal name of the Supplier", "Invoice details", None, None, None,
                  "Place of supply", "Supply Attract Reverse Charge", "Rate (%)", "Taxable Value (INR)",
                  "Tax Amount", None, None, None])
    sheet.append([None, None, "Invoice number", "Invoice type", "Invoice Date", "Invoice Value",
                  None, None, None, None, "Integrated Tax", "Central Tax", "State/UT tax", "Cess"])
    sheet.append(["27ABCDE1234F1Z5", "Alpha Supplies", "INV-PORTAL-1", "Regular", date(2026, 11, 6),
                  1180, "Maharashtra", "No", 18, 1000, 180, 0, 0, 0])
    content = io.BytesIO()
    workbook.save(content)

    parsed = parse_sheet(content.getvalue(), "gst-portal-2a.xlsx", None, "test", import_gst_return=True)
    assert len(parsed.vouchers) == 1
    draft = parsed.vouchers[0]
    assert draft.voucher_type == "Purchase"
    assert draft.reference == "INV-PORTAL-1"
    assert draft.party == "Alpha Supplies"
    assert draft.date == date(2026, 11, 6)
    assert draft.debit == draft.credit == Decimal("1180.00")
    assert not draft.errors


def test_tax_invoice_workbook_with_offset_columns_groups_invoice_lines():
    from openpyxl import Workbook
    from app.domains.documents.parsers import parse_sheet

    workbook = Workbook()
    sheet = workbook.active
    sheet.append([None, "PURCHASE"])
    sheet.append([None, "Name and address of", None, "GSTIN", "Taxinvoice No.", "Date of Tax",
                  "Name", "Code", "Quantity /", "Taxable", "Amount", "Amount", "Amount", "Total"])
    sheet.append([None, "of selling dealer", None, None, None, "invoice", None, None, "Measure",
                  "value of", "of IGST tax", "of CGST tax", "of SGST tax", "amount of"])
    sheet.append([None, None, None, None, None, None, None, None, "ITEM", "goods",
                  "charged.", "charged.", "charged.", "taxinvoice"])

    for taxable, tax in ((100, 4.5), (200, 9)):
        row = [None] * 14
        row[1] = "Alpha Supplies"
        row[3] = "27ABCDE1234F1Z5"
        row[4] = "INV-CSV-1"
        row[5] = date(2026, 11, 7)
        row[9] = taxable
        row[10] = 0
        row[11] = tax
        row[12] = tax
        row[13] = 327.19
        sheet.append(row)

    content = io.BytesIO()
    workbook.save(content)
    parsed = parse_sheet(content.getvalue(), "offset-columns.xlsx", None, "test")

    assert len(parsed.vouchers) == 1
    draft = parsed.vouchers[0]
    assert draft.voucher_type == "Purchase"
    assert draft.reference == "INV-CSV-1"
    assert draft.date == date(2026, 11, 7)
    assert draft.party == "Alpha Supplies"
    assert draft.gstin == "27ABCDE1234F1Z5"
    assert draft.invoice_total == Decimal("327.19")
    assert draft.debit == draft.credit == Decimal("327.19")
    round_off = next(line for line in draft.lines if line.ledger == "Round Off")
    assert round_off.amount == Decimal("0.19") and round_off.is_debit
    assert not draft.errors


def test_offset_tax_invoice_sales_uses_customer_and_gstin_from_row():
    from openpyxl import Workbook
    from app.domains.documents.parsers import parse_sheet

    workbook = Workbook()
    sheet = workbook.active
    sheet.append([None, "SALE"])
    sheet.append([None, "Name and address of", None, "GSTIN", "Taxinvoice No.", "Date of Tax",
                  "Name", "Code", "Quantity /", "Taxable", "Amount", "Amount", "Amount", "Total"])
    sheet.append([None, "of selling dealer", None, None, None, "invoice", None, None, "Measure",
                  "value of", "of IGST tax", "of CGST tax", "of SGCT tax", "amount of"])
    sheet.append([None, None, None, None, None, None, None, None, "ITEM", "goods",
                  "charged.", "charged.", "charged.", "taxinvoice"])
    sheet.append([None, "Buyer Ltd", None, "27ABCDE1234F1Z5", "S-001", date(2026, 11, 7),
                  None, None, None, 1000, 0, 25, 25, 1050])

    content = io.BytesIO()
    workbook.save(content)
    parsed = parse_sheet(content.getvalue(), "offset-sales.xlsx", None, "test")

    assert len(parsed.vouchers) == 1
    draft = parsed.vouchers[0]
    assert draft.voucher_type == "Sales"
    assert draft.party == "Buyer Ltd"
    assert draft.gstin == "27ABCDE1234F1Z5"
    assert not draft.requires_party_ledger
    assert draft.debit == draft.credit == Decimal("1050.00")
    assert not draft.errors


def test_gst_compact_supplier_export_headers_parse_with_underscored_2a_filename():
    from openpyxl import Workbook
    from app.domains.documents.parsers import parse_sheet

    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "B2B"
    sheet.append(["SR NO", "INVOICE NO", "INVOICE DT", "GSTIN", "REV. CHRG", "NAME",
                  "RATE", "TAX. VAL", "IGST", "CGST", "SGST", "CESS"])
    sheet.append([1, "INV-5", date(2026, 11, 7), "27ABCDE1234F1Z5", "N", "Epsilon Traders",
                  5, 100, 0, 2.5, 2.5, 0])
    sheet.append([2, "INV-5", date(2026, 11, 7), "27ABCDE1234F1Z5", "N", "Epsilon Traders",
                  18, 50, 9, 0, 0, 0])
    content = io.BytesIO()
    workbook.save(content)

    parsed = parse_sheet(content.getvalue(), "sciGST_2a.xlsx", None, "test", import_gst_return=True)

    assert len(parsed.vouchers) == 1
    draft = parsed.vouchers[0]
    assert draft.reference == "INV-5"
    assert draft.party == "Epsilon Traders"
    assert draft.debit == draft.credit == Decimal("164.00")
    assert not draft.errors


def test_gst_workbook_skips_total_footer_and_explains_missing_b2b_table():
    from openpyxl import Workbook
    from app.domains.documents.parsers import parse_sheet

    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "B2B"
    sheet.append(["Supplier Name", "GSTIN", "Invoice No", "Invoice Date", "Invoice Value",
                  "Taxable Value", "IGST"])
    sheet.append(["Total", None, None, None, None, 1000, 180])
    content = io.BytesIO()
    workbook.save(content)

    parsed = parse_sheet(content.getvalue(), "gstr2a.xlsx", None, "test", import_gst_return=True)
    assert parsed.vouchers == []
    assert any("No invoice rows" in warning for warning in parsed.warnings)

    summary = Workbook()
    summary.active["A1"] = "GSTR-2A summary"
    content = io.BytesIO()
    summary.save(content)
    parsed = parse_sheet(content.getvalue(), "gstr2a-summary.xlsx", None, "test", import_gst_return=True)
    assert parsed.vouchers == []
    assert any("No supported GST B2B invoice table" in warning for warning in parsed.warnings)


def test_tax_invoice_form_groups_contiguous_detail_rows_into_one_invoice():
    from app.domains.documents.parsers import parse_sheet

    def row(**cells):
        values = [None] * 17
        for column, value in cells.items():
            values[ord(column) - ord("A")] = value
        return values

    header = row(A="Name and address of", C="GSTIN", D="Taxinvoice No.", E="Date of Tax",
                 I="Taxable value of goods", J="Amount IGST", K="Amount CGST", L="Amount SGST",
                 M="Total amount of taxinvoice")
    rows = [
        row(D="M/S FAIZAN TRADING"), row(A="(ii) GSTIN", B="09DHEPA2215K1ZM"),
        row(F="SALE"), header,
        row(A="U.P", C="B2C", D=40, E=date(2026, 10, 3), I=100, J=0, K=2, L=2, M=104),
        row(A="U.P", C="B2C", D=40, E=date(2026, 10, 3), I=50, J=0, K=1, L=1, M=52),
        row(A="U.P", C="B2C", G=6111, H=1, I=25, J=0, K=0.5, L=0.5, M=26),
        row(D="M/S Rijavan And Sons"), row(A="(ii) TIN", C="09BTPPR6399A1ZZ"),
        row(F="PURCHASE"), header,
        row(A="SHIVANSHI KNITWEARS", C="03BDZPG1514L1ZF", D="TI/118", E=date(2026, 10, 13),
            I=200, J=10, K=0, L=0, M=210),
        row(A="SHIVANSHI KNITWEARS", C="03BDZPG1514L1ZF", D="TI/118", E=date(2026, 10, 13),
            I=300, J=15, K=0, L=0, M=315),
        row(G=6006, H=1, I=100, J=5, K=0, L=0, M=105),
        [None] * 17,
        row(I=600, J=30, K=0, L=0, M=630),
    ]

    parsed = parse_sheet(make_xlsx(rows), "continued-invoice.xlsx", None, "test", "Cash")
    assert len(parsed.vouchers) == 2
    sale, purchase = parsed.vouchers
    assert (sale.voucher_type, sale.reference, sale.date, sale.place_of_supply) == (
        "Sales", "40", date(2026, 10, 3), "U.P"
    )
    assert sale.debit == sale.credit == Decimal("182.00")
    assert sale.errors == []
    assert (purchase.voucher_type, purchase.reference, purchase.date, purchase.party) == (
        "Purchase", "TI/118", date(2026, 10, 13), "SHIVANSHI KNITWEARS"
    )
    assert purchase.debit == purchase.credit == Decimal("630.00")
    assert purchase.supplier_reference == "TI/118"
    assert purchase.errors == []


def test_tax_invoice_form_imports_sales_and_purchase_products_as_inventory_lines():
    from app.domains.documents.parsers import parse_sheet
    from app.domains.documents.service import _voucher_out

    def row(**cells):
        values = [None] * 17
        for column, value in cells.items():
            values[ord(column) - ord("A")] = value
        return values

    header = row(A="Name and address of", C="GSTIN", D="Taxinvoice No.", E="Date of Tax",
                 F="Name", G="HSN CODE", H="Quantity / Measure", I="Taxable value of goods",
                 J="Amount IGST", K="Amount CGST", L="Amount SGST", M="Total amount of taxinvoice",
                 N="Product Code")
    rows = [
        row(D="M/S FAIZAN TRADING"), row(A="(ii) GSTIN", B="09DHEPA2215K1ZM"),
        row(F="SALE"), header, row(H="PC"),
        row(A="U.P", C="B2C", D="S-1", E=date(2026, 10, 3), F="Blue Shirt", G="6205", H=2,
            N="SHIRT-01",
            I=100, J=0, K=2.5, L=2.5, M=105),
        row(A="U.P", C="B2C", D="S-1", E=date(2026, 10, 3), F="Red Shirt", G="6206", H=3,
            N="SHIRT-02",
            I=150, J=0, K=3.75, L=3.75, M=157.5),
        row(D="M/S Rijavan And Sons"), row(A="(ii) TIN", C="09BTPPR6399A1ZZ"),
        row(F="PURCHASE"), header, row(H="PC"),
        row(A="SHIVANSHI KNITWEARS", C="03BDZPG1514L1ZF", D="P-1", E=date(2026, 10, 13),
            F="Cotton Fabric", G="5208", H=4, N="FAB-08", I=200, J=10, K=0, L=0, M=210),
        row(A="SHIVANSHI KNITWEARS", C="03BDZPG1514L1ZF", D="P-1", E=date(2026, 10, 13),
            F="Lining Fabric", G="5903", H=5, N="FAB-03", I=300, J=15, K=0, L=0, M=315),
    ]

    parsed = parse_sheet(make_xlsx(rows), "itemized-tax-invoices.xlsx", None, "test", "Cash")
    assert len(parsed.vouchers) == 2
    sale, purchase = parsed.vouchers
    assert sale.voucher_type == "Sales" and sale.reference == "S-1"
    assert [(line.stock_item, line.quantity, line.unit, line.rate, line.amount, line.direction, line.hsn_code, line.product_code)
            for line in sale.inventory] == [
        ("Blue Shirt", Decimal("2"), "PC", Decimal("50.0000"), Decimal("100"), "out", "6205", "SHIRT-01"),
        ("Red Shirt", Decimal("3"), "PC", Decimal("50.0000"), Decimal("150"), "out", "6206", "SHIRT-02"),
    ]
    assert [line.product_code for line in _voucher_out(sale, None).inventory] == ["SHIRT-01", "SHIRT-02"]
    assert purchase.voucher_type == "Purchase" and purchase.reference == "P-1"
    assert [(line.stock_item, line.quantity, line.unit, line.rate, line.amount, line.direction)
            for line in purchase.inventory] == [
        ("Cotton Fabric", Decimal("4"), "PC", Decimal("50.0000"), Decimal("200"), "in"),
        ("Lining Fabric", Decimal("5"), "PC", Decimal("60.0000"), Decimal("300"), "in"),
    ]
    assert all(not draft.errors and draft.debit == draft.credit for draft in parsed.vouchers)


def test_csv_without_voucher_numbers_groups_until_balanced_and_needs_a_type(server, api, ws_url, org_id):
    ctx = ctx_for(server, api, ws_url, org_id)
    csv_text = "Date,Ledger,Debit,Credit\n05-11-2026,Rent,100,\n05-11-2026,Cash,,100\n05-11-2026,Rent,7,\n05-11-2026,Cash,,7\n"
    doc = upload(ctx, "n.csv", csv_text.encode()).json()
    assert ctx.call("GET", f"/documents/{doc['id']}/import/preview")[0].status_code == 422                          # no Voucher Type column, none supplied
    p = ctx.call("GET", f"/documents/{doc['id']}/import/preview", params={"voucher_type": "Journal"})[0].json()
    assert len(p["vouchers"]) == 2 and all(v["voucher_type"] == "Journal" and not v["errors"] for v in p["vouchers"])
    assert p["vouchers"][0]["reference"].startswith("XLS-") and p["vouchers"][0]["reference"] != p["vouchers"][1]["reference"]


def test_vouchrit_sample_templates_are_parsed_by_voucher_section(server, api, ws_url, org_id):
    ctx = ctx_for(server, api, ws_url, org_id)
    sample_dir = Path(__file__).resolve().parents[3] / "apps" / "web" / "public" / "templates" / "vouchers"
    files = sorted(sample_dir.glob("*.xlsx"))
    assert len(files) == 9

    for path in files:
        doc = upload(ctx, path.name, path.read_bytes()).json()
        response, _ = ctx.call("GET", f"/documents/{doc['id']}/import/preview")
        assert response.status_code == 200, (path.name, response.text)
        preview = response.json()
        assert preview["valid_count"] == 2 and preview["error_count"] == 0, (path.name, preview)
        first = preview["vouchers"][0]
        is_journal = "journal" in path.name
        if is_journal:
            assert first["date"] and first["total"] == "1180.00"
            assert first["voucher_type"] == "Journal" and len(first["lines"]) == 3
        else:
            assert first["date"] and first["total"] == "8981.37"
        if is_journal:
            pass
        elif "credit_note" in path.name or "credit-note" in path.name:
            assert first["voucher_type"] == "Credit Note"
        elif "debit_note" in path.name or "debit-note" in path.name:
            assert first["voucher_type"] == "Debit Note"
        elif "purchase" in path.name:
            assert first["voucher_type"] == "Purchase" and first["supplier_reference"] == "AS/1965/22"
        else:
            assert first["voucher_type"] == "Sales"
        if "itemiz" in path.name and "non_itemize" not in path.name and "non-itemize" not in path.name:
            assert len(first["inventory"]) == 3, path.name
            assert first["inventory"][0]["hsn_code"] == "15121910"
            assert first["inventory"][0]["gst_rate"] == "5"


def test_itemized_vouchrit_purchase_posts_default_ledgers_and_inventory(server, api, ws_url, org_id):
    from app.domains.documents.parsers import parse_sheet

    sample = Path(__file__).resolve().parents[3] / "apps" / "web" / "public" / "templates" / "vouchers" / "purchase-itemized.xlsx"
    parsed = parse_sheet(sample.read_bytes(), sample.name, None, "test")
    stock_names = {line.stock_item for draft in parsed.vouchers for line in draft.inventory}
    ledger_names = {"Bharat Traders", "Atul Sales", "Purchase Account", "Input CGST", "Input SGST"}
    ctx = ctx_for(server, api, ws_url, org_id, masters={
        "ledger": [{"name": name, "parent": "Current Assets"} for name in ledger_names],
        "voucher_type": VTYPES,
        "stock_item": [{"name": name} for name in stock_names],
        "unit": [{"name": name} for name in ("Pkt", "CASE")],
    })
    doc = upload(ctx, sample.name, sample.read_bytes()).json()
    response, bridge = ctx.call("POST", f"/documents/{doc['id']}/import/post", json={})
    assert response.status_code == 200, response.text
    assert response.json()["succeeded"] == 2
    first = jobs_of(bridge)[0]["voucher"]
    assert first["voucher_type"] == "Purchase" and first["supplier_reference"] == "AS/1965/22"
    assert first["auto_number"] is True and first["voucher_number"] is None
    assert [(line["ledger"], line["is_debit"]) for line in first["lines"]] == [
        ("Purchase Account", True), ("Input CGST", True), ("Input SGST", True), ("Bharat Traders", False)
    ]
    assert first["lines"][0]["is_inventory_accounting"] is True
    assert first["lines"][-1]["bill_ref"] == "AS/1965/22"
    assert len(first["inventory"]) == 3
    assert first["inventory"][0]["direction"] == "in" and first["inventory"][0]["stock_item"] in stock_names
    assert first["inventory"][0]["accounting_ledger"] == "Purchase Account"


def test_sales_invoice_post_assigns_buyer_and_sales_ledger(server, api, ws_url, org_id, monkeypatch):
    from app.domains.documents import parsers

    buyer = "Rahman Undergarments"
    stock_item = "Socks in Dozn"
    draft = parsers.Draft(
        index=1,
        voucher_type="Sales",
        date=date(2026, 11, 15),
        reference="89",
        narration="Sales invoice 89",
        party=buyer,
        invoice_total=Decimal("35910.00"),
        lines=[
            parsers.Line(
                "Sales Account", Decimal("34200.00"), False,
                ledger_candidates=("Sales Account", "Sales"),
                is_inventory_accounting=True,
            ),
            parsers.Line("Output CGST", Decimal("855.00"), False),
            parsers.Line("Output SGST", Decimal("855.00"), False),
            parsers.Line(buyer, Decimal("35910.00"), True, is_party=True),
        ],
        inventory=[
            parsers.InventoryLine(
                stock_item, Decimal("300"), "doz", Decimal("114.00"), Decimal("34200.00"), "out",
                accounting_ledger_candidates=("Sales Account", "Sales"),
            )
        ],
    )
    monkeypatch.setattr(parsers, "pdf_requires_ocr", lambda _data: False)
    monkeypatch.setattr(parsers, "parse_invoice_pdf", lambda *_args: parsers.Parsed(vouchers=[draft]))
    ctx = ctx_for(server, api, ws_url, org_id, masters={
        "ledger": [
            {"name": name, "parent": "Current Assets"}
            for name in (buyer, "Sales Account", "Output CGST", "Output SGST")
        ],
        "voucher_type": VTYPES,
        "stock_item": [{"name": stock_item}],
        "unit": [{"name": "doz"}],
    })
    document = upload(ctx, "sales-89.pdf", PDF, kind="invoice").json()

    response, bridge = ctx.call("POST", f"/documents/{document['id']}/import/post", json={})

    assert response.status_code == 200, response.text
    assert response.json()["succeeded"] == 1
    voucher = jobs_of(bridge)[0]["voucher"]
    party = next(line for line in voucher["lines"] if line["is_party"])
    sales_line = next(line for line in voucher["lines"] if line["is_inventory_accounting"])
    assert (party["ledger"], party["bill_ref"], party["is_debit"]) == (buyer, "89", True)
    assert (sales_line["ledger"], sales_line["is_debit"]) == ("Sales Account", False)
    assert voucher["inventory"][0]["accounting_ledger"] == "Sales Account"


def test_sheet_problems_are_reported_per_row(server, api, ws_url, org_id):
    ctx = ctx_for(server, api, ws_url, org_id)
    bad = "Date,Voucher Type,Voucher No,Ledger,Debit,Credit\n05-11-2026,Journal,J1,Rent,-5,\n05-11-2026,Journal,J1,Cash,1.234,2\n05-11-2026,Journal,J1,Bank,,\n"
    doc = upload(ctx, "bad.csv", bad.encode()).json()
    errors = ctx.call("GET", f"/documents/{doc['id']}/import/preview")[0].json()["vouchers"][0]["errors"]
    joined = " | ".join(errors)
    assert "Row 2" in joined and "negative" in joined and "Row 3" in joined and "decimals" in joined and "Row 4" in joined and "no amount" in joined
    nohead = upload(ctx, "h.csv", b"Foo,Bar\n1,2\n").json()
    r = ctx.call("GET", f"/documents/{nohead['id']}/import/preview", params={"voucher_type": "Journal"})[0]
    assert r.status_code == 422 and "Missing column" in r.json()["detail"]
    broken = upload(ctx, "broken.xlsx", b"PK\x03\x04 this is not really a workbook").json()
    assert ctx.call("GET", f"/documents/{broken['id']}/import/preview", params={"voucher_type": "Journal"})[0].status_code == 422


def test_preview_can_check_ledgers_and_types_against_tally(server, api, ws_url, org_id):
    ctx = ctx_for(server, api, ws_url, org_id, masters=MASTERS)
    xml = tally_xml(xml_voucher("J-1"), xml_voucher("J-2", dr="Nonexistent Ledger"), xml_voucher("J-3", vtype="Mystery Voucher"))
    doc = upload(ctx, "t.xml", xml).json()
    p = ctx.call("GET", f"/documents/{doc['id']}/import/preview", params={"check_tally": "true"})[0].json()
    assert p["checked_against_tally"] is True and p["valid_count"] == 1
    assert "Ledger 'Nonexistent Ledger' does not exist in Tally." in p["vouchers"][1]["errors"]
    assert "Voucher type 'Mystery Voucher' does not exist in Tally." in p["vouchers"][2]["errors"]
    assert ctx.call("GET", f"/documents/{doc['id']}/import/preview", params={"check_tally": "true"})[0].status_code == 200
    r = api.get(f"/companies/{ctx.company_id}/documents/{doc['id']}/import/preview", params={"check_tally": "true"})     # no Bridge connected now
    assert r.status_code == 503
    # Everything that only touches our own database keeps working while the connector is offline.
    base = f"/companies/{ctx.company_id}"
    assert api.get(f"{base}/documents/{doc['id']}/import/preview").status_code == 200
    assert api.get(f"{base}/documents").json()["total"] == 1 and api.get(f"{base}/exports").status_code == 200
    assert api.get(f"{base}/documents/{doc['id']}/download").content == xml
    up = api.post(f"{base}/documents", files={"file": ("offline.pdf", PDF)})
    assert up.status_code == 201 and api.delete(f"{base}/documents/{up.json()['id']}").status_code == 204
    # ... while anything that has to read or write Tally says so, and sends nothing.
    assert api.post(f"{base}/documents/{doc['id']}/import/post", json={}).status_code == 503
    assert api.post(f"{base}/exports", json={"report": "trial-balance"}).status_code == 503


def test_ledger_mappings_resolve_direct_and_default_allocation_ledgers():
    from app.domains.documents import parsers, service

    draft = parsers.Draft(
        index=1,
        voucher_type="Purchase",
        date=TODAY,
        reference="P-1",
        narration="Purchase invoice",
        party="New Supplier",
        lines=[
            parsers.Line("New Supplier", Decimal("100"), False, is_party=True),
            parsers.Line(
                "Purchase Account",
                Decimal("100"),
                True,
                ledger_candidates=("Purchase Account", "Purchases"),
                is_inventory_accounting=True,
            ),
        ],
        inventory=[
            parsers.InventoryLine(
                "Widget", Decimal("1"), "Nos", Decimal("100"), Decimal("100"), "in",
                accounting_ledger_candidates=("Purchase Account", "Purchases"),
            )
        ],
    )

    service._apply_ledger_mappings(
        [draft],
        {"New Supplier": "Existing Supplier", "Purchases": "Existing Purchases"},
    )
    service._check_against_tally(
        draft,
        {"existing supplier": "Existing Supplier", "existing purchases": "Existing Purchases"},
        {"purchase": "Purchase"},
        {"widget": "Widget"},
        {"nos": "Nos"},
    )

    assert draft.party == "Existing Supplier"
    assert draft.lines[0].ledger == "Existing Supplier"
    assert draft.lines[1].ledger == "Existing Purchases" and draft.lines[1].ledger_candidates is None
    assert draft.inventory[0].accounting_ledger == "Existing Purchases"
    assert draft.inventory[0].accounting_ledger_candidates is None
    assert draft.errors == []


def test_inventory_master_mappings_resolve_stock_items_and_units():
    from app.domains.documents import parsers, service

    draft = parsers.Draft(
        index=1,
        voucher_type="Purchase",
        date=TODAY,
        reference="P-2",
        narration="Purchase invoice",
        lines=[
            parsers.Line("Purchase Account", Decimal("100"), True),
            parsers.Line("Existing Supplier", Decimal("100"), False),
        ],
        inventory=[
            parsers.InventoryLine(
                "Unknown Widget", Decimal("1"), "Pieces", Decimal("100"), Decimal("100"), "in",
            )
        ],
    )

    service._apply_inventory_master_mappings(
        [draft],
        {"unknown widget": "Existing Widget"},
        {"pieces": "Each"},
    )
    service._check_against_tally(
        draft,
        {"purchase account": "Purchase Account", "existing supplier": "Existing Supplier"},
        {"purchase": "Purchase"},
        {"existing widget": "Existing Widget"},
        {"each": "Each"},
        {"existing widget": "Each"},
    )

    assert draft.inventory[0].stock_item == "Existing Widget"
    assert draft.inventory[0].unit == "Each"
    assert draft.errors == []


def test_import_preview_and_post_map_a_missing_ledger_to_an_existing_one(server, api, ws_url, org_id):
    ctx = ctx_for(server, api, ws_url, org_id, masters=MASTERS)
    doc = upload(ctx, "mapped.xml", tally_xml(xml_voucher("M-1", dr="New Expense Ledger"))).json()
    mappings = {"New Expense Ledger": "Sales Account"}
    preview, _ = ctx.call(
        "POST",
        f"/documents/{doc['id']}/import/preview",
        json={"check_tally": True, "ledger_mappings": mappings},
    )

    assert preview.status_code == 200, preview.text
    assert preview.json()["valid_count"] == 1
    assert preview.json()["vouchers"][0]["errors"] == []
    assert preview.json()["vouchers"][0]["lines"][0]["ledger"] == "Sales Account"

    posted, bridge = ctx.call("POST", f"/documents/{doc['id']}/import/post", json={"ledger_mappings": mappings})
    assert posted.status_code == 200, posted.text
    assert posted.json()["succeeded"] == 1
    voucher = jobs_of(bridge)[0]["voucher"]
    assert voucher["lines"][0]["ledger"] == "Sales Account"


def test_import_preview_and_post_map_missing_inventory_masters(server, api, ws_url, org_id, monkeypatch):
    from app.domains.documents import parsers

    def parsed_invoice():
        return parsers.Parsed(vouchers=[parsers.Draft(
            index=1,
            voucher_type="Purchase Invoice",
            date=TODAY,
            reference="P-2",
            narration="Purchase invoice",
            party="New Supplier",
            invoice_total=Decimal("100"),
            lines=[
                parsers.Line("Purchase Account", Decimal("100"), True, is_inventory_accounting=True),
                parsers.Line("New Supplier", Decimal("100"), False, is_party=True),
            ],
            inventory=[
                parsers.InventoryLine(
                    "Unknown Widget", Decimal("1"), "Pieces", Decimal("100"), Decimal("100"), "in",
                    accounting_ledger="Purchase Account",
                )
            ],
        )])

    monkeypatch.setattr(parsers, "pdf_requires_ocr", lambda _data: False)
    monkeypatch.setattr(parsers, "parse_invoice_pdf", lambda *_args: parsed_invoice())
    ctx = ctx_for(server, api, ws_url, org_id, masters={
        "ledger": [
            {"name": "Existing Supplier", "parent": "Sundry Creditors"},
            {"name": "Purchase Account", "parent": "Purchase Accounts"},
        ],
        "voucher_type": VTYPES,
        "stock_item": [{"name": "Existing Widget", "baseunits": "Each"}],
        "unit": [{"name": "Each"}],
    })
    document = upload(ctx, "mapped-inventory.pdf", PDF, kind="invoice").json()
    mappings = {
        "ledger_mappings": {"New Supplier": "Existing Supplier"},
        "voucher_type_mappings": {"Purchase Invoice": "Purchase"},
        "stock_item_mappings": {"Unknown Widget": "Existing Widget"},
        "unit_mappings": {"Pieces": "Each"},
    }

    preview, _ = ctx.call(
        "POST",
        f"/documents/{document['id']}/import/preview",
        json={"check_tally": True, **mappings},
    )

    assert preview.status_code == 200, preview.text
    assert preview.json()["valid_count"] == 1
    assert preview.json()["vouchers"][0]["errors"] == []
    assert preview.json()["vouchers"][0]["voucher_type"] == "Purchase"
    assert preview.json()["vouchers"][0]["inventory"][0]["stock_item"] == "Existing Widget"
    assert preview.json()["vouchers"][0]["inventory"][0]["unit"] == "Each"

    posted, bridge = ctx.call("POST", f"/documents/{document['id']}/import/post", json=mappings)

    assert posted.status_code == 200, posted.text
    assert posted.json()["succeeded"] == 1
    voucher = jobs_of(bridge)[0]["voucher"]
    assert voucher["voucher_type"] == "Purchase"
    assert voucher["inventory"][0]["stock_item"] == "Existing Widget"
    assert voucher["inventory"][0]["unit"] == "Each"


# ------------------------------------------------------------------ posting

def jobs_of(bridge):
    return [c["job"] for c in bridge.commands if c["type"] == "job"]


def test_post_sends_valid_vouchers_with_tallys_spelling_and_skips_bad_ones(server, api, ws_url, org_id):
    ctx = ctx_for(server, api, ws_url, org_id, masters=MASTERS)
    xml = tally_xml(xml_voucher("J-1", dr="rent", cr="CASH", vtype="journal"), xml_voucher("J-2", dr="Ghost"))
    doc = upload(ctx, "t.xml", xml).json()
    r, bridge = ctx.call("POST", f"/documents/{doc['id']}/import/post", json={})
    assert r.status_code == 200, r.text
    res = r.json()
    assert (res["attempted"], res["succeeded"], res["skipped"], res["failed"], res["remaining"]) == (2, 1, 1, 0, 0)
    sent = jobs_of(bridge)
    assert len(sent) == 1 and sent[0]["operation"] == "create_voucher"                                              # the bad voucher never reaches Tally
    v = sent[0]["voucher"]
    assert v["voucher_type"] == "Journal" and v["reference"] == "J-1" and v["date"] == "2026-11-05" and v["narration"] == "Test"
    assert [(l["ledger"], l["amount"], l["is_debit"]) for l in v["lines"]] == [("Rent", "100.00", True), ("Cash", "100.00", False)]    # canonical spelling
    by = {x["reference"]: x["posting"] for x in res["results"]}
    assert by["J-1"]["status"] == "SUCCEEDED" and by["J-1"]["job_id"] and by["J-2"]["status"] == "SKIPPED" and "Ghost" in by["J-2"]["error"]


def test_posting_twice_never_posts_a_voucher_twice(server, api, ws_url, org_id):
    ctx = ctx_for(server, api, ws_url, org_id, masters=MASTERS)
    doc = upload(ctx, "t.xml", tally_xml(xml_voucher("J-1"), xml_voucher("J-2", amount="5.00"))).json()
    first, b1 = ctx.call("POST", f"/documents/{doc['id']}/import/post", json={})
    assert first.json()["succeeded"] == 2 and len(jobs_of(b1)) == 2
    again, b2 = ctx.call("POST", f"/documents/{doc['id']}/import/post", json={})
    assert again.status_code == 409 and jobs_of(b2) == []
    preview = ctx.call("GET", f"/documents/{doc['id']}/import/preview")[0].json()
    assert preview["posted_count"] == 2 and all(v["posting"]["status"] == "SUCCEEDED" for v in preview["vouchers"])


def test_failed_vouchers_can_be_retried_and_uncertain_ones_never_are(server, api, ws_url, org_id):
    failing = ctx_for(server, api, ws_url, org_id, masters=MASTERS, job_status="failed")
    doc = upload(failing, "t.xml", tally_xml(xml_voucher("J-1"))).json()
    r, _ = failing.call("POST", f"/documents/{doc['id']}/import/post", json={})
    assert r.json()["failed"] == 1 and r.json()["results"][0]["posting"]["status"] == "FAILED"
    failing.data["job_status"] = "success"                                                                          # Tally is fixed; try again
    retry, bridge = failing.call("POST", f"/documents/{doc['id']}/import/post", json={})
    assert retry.json()["succeeded"] == 1 and len(jobs_of(bridge)) == 1

    silent = ctx_for(server, api, ws_url, org_id, masters=MASTERS, job_status="silent")
    doc2 = upload(silent, "u.xml", tally_xml(xml_voucher("J-9", amount="9.00"))).json()
    r, _ = silent.call("POST", f"/documents/{doc2['id']}/import/post", json={})
    assert r.status_code == 200 and r.json()["uncertain"] == 1 and r.json()["failed"] == 0                         # lost reply is UNCERTAIN, never FAILED
    job_id = r.json()["results"][0]["posting"]["job_id"]
    blocked, bridge = silent.call("POST", f"/documents/{doc2['id']}/import/post", json={})
    assert blocked.status_code == 409 and "uncertain" in blocked.json()["detail"].lower() and jobs_of(bridge) == []

    db_exec(
        "update sync_jobs set status = 'FAILED', error = :error where id = :i",
        error="TALLY_VALIDATION_ERROR: Voucher date is missing.",
        i=uid(job_id),
    )
    refreshed = silent.call("GET", f"/documents/{doc2['id']}/import/preview")[0].json()
    assert refreshed["vouchers"][0]["posting"]["status"] == "FAILED"
    assert "Voucher date is missing" in refreshed["vouchers"][0]["posting"]["error"]
    silent.data["job_status"] = "success"
    again, bridge = silent.call("POST", f"/documents/{doc2['id']}/import/post", json={})
    assert again.status_code == 200 and again.json()["succeeded"] == 1 and len(jobs_of(bridge)) == 1               # final failure after reconnect is retryable


def test_post_in_batches_reports_what_remains(server, api, ws_url, org_id):
    ctx = ctx_for(server, api, ws_url, org_id, masters=MASTERS)
    doc = upload(ctx, "t.xml", tally_xml(*[xml_voucher(f"J-{i}", amount=f"{i}.00") for i in range(1, 6)])).json()
    r1, b1 = ctx.call("POST", f"/documents/{doc['id']}/import/post", json={"limit": 2})
    assert (r1.json()["attempted"], r1.json()["remaining"]) == (2, 3) and [j["voucher"]["reference"] for j in jobs_of(b1)] == ["J-1", "J-2"]
    r2, b2 = ctx.call("POST", f"/documents/{doc['id']}/import/post", json={"limit": 200})
    assert (r2.json()["attempted"], r2.json()["remaining"]) == (3, 0) and [j["voucher"]["reference"] for j in jobs_of(b2)] == ["J-3", "J-4", "J-5"]
    assert ctx.call("POST", f"/documents/{doc['id']}/import/post", json={"limit": 201})[0].status_code == 422


def test_post_refuses_when_offline_busy_or_nothing_valid(server, api, ws_url, org_id):
    ctx = ctx_for(server, api, ws_url, org_id, masters=MASTERS)
    doc = upload(ctx, "t.xml", tally_xml(xml_voucher("J-1"))).json()
    assert api.post(f"/companies/{ctx.company_id}/documents/{doc['id']}/import/post", json={}).status_code == 503      # connector not connected
    db_exec("update documents set import_state = :s where id = :i", s=json.dumps({"_lock": __import__("datetime").datetime.now(__import__("datetime").timezone.utc).isoformat()}), i=uid(doc["id"]))
    busy, bridge = ctx.call("POST", f"/documents/{doc['id']}/import/post", json={})
    assert busy.status_code == 409 and "in progress" in busy.json()["detail"] and jobs_of(bridge) == []
    assert ctx.call("DELETE", f"/documents/{doc['id']}")[0].status_code == 409                                        # cannot delete mid-posting
    db_exec("update documents set import_state = :s where id = :i", s=json.dumps({"_lock": "2000-01-01T00:00:00+00:00"}), i=uid(doc["id"]))
    assert ctx.call("POST", f"/documents/{doc['id']}/import/post", json={})[0].status_code == 200                      # a stale lock does not block forever


def test_csv_import_posts_with_auto_number_option(server, api, ws_url, org_id):
    ctx = ctx_for(server, api, ws_url, org_id, masters=MASTERS)
    doc = upload(ctx, "n.csv", b"Date,Voucher No,Ledger,Debit,Credit\n05-11-2026,A1,Rent,50,\n05-11-2026,A1,Cash,,50\n").json()
    r, bridge = ctx.call("POST", f"/documents/{doc['id']}/import/post", json={"voucher_type": "Journal", "auto_number": True})
    assert r.status_code == 200 and r.json()["succeeded"] == 1, r.text
    assert jobs_of(bridge)[0]["voucher"]["auto_number"] is True and jobs_of(bridge)[0]["voucher"]["reference"] == "A1"


# ------------------------------------------------------------------ exports

def export(ctx, **body):
    return ctx.call("POST", "/exports", json=body)


def test_daybook_export_is_a_stored_csv_with_exact_decimals(server, api, ws_url, org_id):
    tricky = [*REPORT_VOUCHERS, voucher("g-evil", "Journal", "J-E", D(5), [entry("Rent", "10.00", True), entry("Cash", "10.00", False)], narration='=HYPERLINK("http://evil","x")'),
              voucher("g-evil2", "Journal", "J-F", D(5), [entry("Rent", "3.30", True), entry("Cash", "3.30", False)], narration="-2+3")]
    ctx = ctx_for(server, api, ws_url, org_id, masters=REPORT_BASE, vouchers=tricky)
    r, _ = export(ctx, report="daybook", from_date=D(30), to_date=D(0))
    assert r.status_code == 201, r.text
    doc = r.json()
    assert doc["kind"] == "export" and doc["filename"].startswith("daybook-") and doc["filename"].endswith(".csv")
    assert doc["meta"]["report"] == "daybook" and doc["meta"]["rows"] == 7 and doc["meta"]["params"] == {"from_date": D(30), "to_date": D(0), "hide_zero": True}
    dl, _ = ctx.call("GET", f"/documents/{doc['id']}/download")
    assert dl.status_code == 200 and dl.content.startswith(b"\xef\xbb\xbf")
    lines = dl.content.decode("utf-8-sig").splitlines()
    assert lines[0] == "Date,Voucher Type,Number,Reference,Party,Narration,Amount,Cancelled" and len(lines) == 8
    assert any(",1000.00,No" in l for l in lines)                                                                    # amounts are exact decimal text
    text = dl.content.decode("utf-8-sig")
    assert "'=HYPERLINK" in text and "'-2+3" in text and '\n=HYPERLINK' not in text and ',=HYPERLINK' not in text      # formulas are neutralised
    assert ",'-" not in text.replace("'-2+3", "")                                                                    # but real negative numbers are not mangled


def test_each_report_exports_with_the_right_header(server, api, ws_url, org_id):
    ctx = ctx_for(server, api, ws_url, org_id, masters=REPORT_BASE, vouchers=REPORT_VOUCHERS)
    expected = {
        "sales-register": "Date,Voucher Type", "purchase-register": "Date,Voucher Type", "trial-balance": "Primary Group,Ledger,Group,Opening",
        "profit-loss": "Section,Group,Ledger,Amount", "balance-sheet": "Section,Group,Ledger,Amount", "receivables": "Party,Group,Due",
        "payables": "Party,Group,Due", "stock-summary": "Item,Group,Unit", "stock-valuation": "Item,Group,Unit,Opening Value",
    }
    for report, header in expected.items():
        r, _ = export(ctx, report=report, from_date=D(30), to_date=D(0))
        assert r.status_code == 201, (report, r.text)
        body = ctx.call("GET", f"/documents/{r.json()['id']}/download")[0].content.decode("utf-8-sig")
        assert body.startswith(header), (report, body[:80])
    led, _ = export(ctx, report="ledger", ledger="ABC Traders", from_date=D(30), to_date=D(0))
    body = ctx.call("GET", f"/documents/{led.json()['id']}/download")[0].content.decode("utf-8-sig").splitlines()
    assert body[1].startswith(",Opening balance") and ",2000.00,Dr" in body[1] and body[-1].startswith(",Closing balance") and body[-1].endswith(",2400.00,Dr")
    pl, _ = export(ctx, report="profit-loss")
    rows = ctx.call("GET", f"/documents/{pl.json()['id']}/download")[0].content.decode("utf-8-sig")
    assert "Result,Net profit,,550.00" in rows and "Result,Gross profit,,600.00" in rows


def test_export_history_and_validation(server, api, ws_url, org_id):
    ctx = ctx_for(server, api, ws_url, org_id, masters=REPORT_BASE, vouchers=REPORT_VOUCHERS)
    first, _ = export(ctx, report="trial-balance")
    again, _ = export(ctx, report="trial-balance")
    assert first.status_code == again.status_code == 201 and first.json()["id"] == again.json()["id"]                 # identical bytes are not stored twice
    other, _ = export(ctx, report="profit-loss")
    history, _ = ctx.call("GET", "/exports")
    assert history.json()["total"] == 2 and {d["meta"]["report"] for d in history.json()["items"]} == {"trial-balance", "profit-loss"}
    assert ctx.call("GET", "/documents", params={"kind": "export"})[0].json()["total"] == 2
    assert export(ctx, report="ledger")[0].status_code == 422                                                         # ledger needs a name
    assert export(ctx, report="payroll")[0].status_code == 422
    assert ctx.call("DELETE", f"/documents/{other.json()['id']}")[0].status_code == 204
    assert ctx.call("GET", "/exports")[0].json()["total"] == 1


def test_builtin_voucher_types_are_valid_even_if_tally_lists_none(server, api, ws_url, org_id):
    ctx = ctx_for(server, api, ws_url, org_id, masters={"ledger": LEDGER_ROWS, "voucher_type": []})
    doc = upload(ctx, "b.xml", tally_xml(xml_voucher("J-1", vtype="journal"), xml_voucher("J-2", vtype="Custom Thing"))).json()
    p = ctx.call("GET", f"/documents/{doc['id']}/import/preview", params={"check_tally": "true"})[0].json()
    assert p["vouchers"][0]["errors"] == [] and "Voucher type 'Custom Thing' does not exist in Tally." in p["vouchers"][1]["errors"]
