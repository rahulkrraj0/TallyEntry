import asyncio
import sys
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace
import uuid

import httpx
import pytest

from app.domains.documents.parsers import parse_invoice_pdf_template
from app.domains.import_templates import ImportTemplate, record_successful_use
from app.domains.auth.ratelimit import register_limiter
from tests.conftest import db_exec, uid
from tests.test_bridge_integration import setup_company
from tests.test_reads_masters_vouchers import Ctx


def create_invoice_template(ctx):
    response, _ = ctx.call(
        "POST",
        "/import-templates",
        json={
            "name": "Custom ledger export",
            "kind": "invoice",
            "file_format": "spreadsheet",
            "mapping": {
                "date": "Posting Day",
                "number": "Bill Ref",
                "ledger": "Account Name",
                "debit": "Money Out",
                "credit": "Money In",
                "narration": "Details",
            },
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


@pytest.fixture(autouse=True)
def active_upload_plan(api, org_id):
    db_exec(
        "UPDATE organization_subscriptions SET status='active', expires_at=:expires_at WHERE organization_id=:org_id",
        expires_at=(datetime.now(timezone.utc) + timedelta(days=28)).isoformat(),
        org_id=uid(org_id),
    )


def test_custom_invoice_template_maps_unrecognized_spreadsheet_columns(server, api, ws_url, org_id):
    ctx = Ctx(
        server,
        api,
        ws_url,
        org_id,
        masters={
            "ledger": [
                {"name": "Rent", "parent": "Current Assets"},
                {"name": "Cash", "parent": "Current Assets"},
            ],
            "voucher_type": [{"name": "Journal", "parent": "", "numberingmethod": "Automatic", "isactive": "Yes"}],
        },
    )
    template = create_invoice_template(ctx)
    csv_bytes = (
        "Posting Day,Entry Kind,Bill Ref,Account Name,Money Out,Money In,Details\n"
        "05-11-2026,Journal,JV-10,Rent,1250.00,,November rent\n"
        "05-11-2026,Journal,JV-10,Cash,,1250.00,November rent\n"
    ).encode()
    uploaded, _ = ctx.call(
        "POST",
        "/documents",
        files={"file": ("unusual-layout.csv", csv_bytes, "text/csv")},
    )
    assert uploaded.status_code == 201, uploaded.text
    preview_without_type, _ = ctx.call(
        "GET",
        f"/documents/{uploaded.json()['id']}/import/preview",
        params={"template_id": template["id"]},
    )
    assert preview_without_type.status_code == 200, preview_without_type.text
    assert preview_without_type.json()["error_count"] == 1
    assert "Voucher type is missing." in preview_without_type.json()["vouchers"][0]["errors"]

    preview, _ = ctx.call(
        "GET",
        f"/documents/{uploaded.json()['id']}/import/preview",
        params={"template_id": template["id"], "voucher_type": "Journal"},
    )
    assert preview.status_code == 200, preview.text
    result = preview.json()
    assert result["valid_count"] == 1
    assert result["vouchers"][0]["reference"] == "JV-10"
    assert result["vouchers"][0]["voucher_type"] == "Journal"
    assert [(line["ledger"], line["side"], line["amount"]) for line in result["vouchers"][0]["lines"]] == [
        ("Rent", "Dr", "1250.00"),
        ("Cash", "Cr", "1250.00"),
    ]
    posted, _ = ctx.call(
        "POST",
        f"/documents/{uploaded.json()['id']}/import/post",
        json={"template_id": template["id"], "voucher_type": "Journal"},
    )
    assert posted.status_code == 200 and posted.json()["succeeded"] == 1, posted.text
    usage = db_exec(
        "SELECT successful_uses FROM import_templates WHERE id=:id",
        id=uid(template["id"]),
    )
    assert usage[0][0] == 1


def test_custom_templates_are_company_scoped_and_malformed_mappings_are_rejected(server, api, ws_url, org_id):
    first = Ctx(server, api, ws_url, org_id)
    template = create_invoice_template(first)
    register_limiter.hits.clear()
    other_api = httpx.Client(base_url=server + "/api/v1", timeout=15)
    try:
        registration = other_api.post(
            "/auth/register",
            json={
                "full_name": "Other User",
                "organization_name": "Other Org",
                "email": f"other-{uuid.uuid4().hex[:10]}@example.com",
                "contact_phone": "9876543210",
                "password": "Valid-Passw0rd",
            },
        )
        assert registration.status_code == 201, registration.text
        other_org_id = registration.json()["organization"]["id"]
        db_exec(
            "UPDATE users SET email_verified_at=:now WHERE id=:id",
            now=datetime.now(timezone.utc).replace(tzinfo=None),
            id=uid(registration.json()["user"]["id"]),
        )
        db_exec(
            "UPDATE organization_subscriptions SET status='legacy' WHERE organization_id=:id",
            id=uid(other_org_id),
        )
        other_api.headers["Authorization"] = "Bearer " + other_api.cookies.get("tallyentry_token")
        other_api.cookies.clear()
        second = Ctx(server, other_api, ws_url, other_org_id)
        listed, _ = second.call("GET", "/import-templates", params={"kind": "invoice"})
        assert listed.status_code == 200 and listed.json() == []
        hidden, _ = second.call("DELETE", f"/import-templates/{template['id']}")
        assert hidden.status_code == 404
    finally:
        other_api.close()

    malformed, _ = first.call(
        "POST",
        "/import-templates",
        json={
            "name": "Bad mapping",
            "kind": "invoice",
            "file_format": "spreadsheet",
            "mapping": {"date": "Same", "ledger": "Same", "debit": "Dr", "credit": "Cr"},
        },
    )
    assert malformed.status_code == 422

    with_entry_type, _ = first.call(
        "POST",
        "/import-templates",
        json={
            "name": "Should reject entry type",
            "kind": "invoice",
            "file_format": "spreadsheet",
            "mapping": {"date": "Posting Day", "type": "Entry Kind", "ledger": "Account Name", "debit": "Money Out", "credit": "Money In"},
        },
    )
    assert with_entry_type.status_code == 422

    duplicate_mapping, _ = first.call(
        "POST",
        "/import-templates",
        json={
            "name": "Different Name Same Mapping",
            "kind": "invoice",
            "file_format": "spreadsheet",
            "mapping": {
                "date": "posting day",
                "number": "bill ref",
                "ledger": "account name",
                "debit": "money out",
                "credit": "money in",
                "narration": "details",
            },
        },
    )
    assert duplicate_mapping.status_code == 409
    assert "already exists" in duplicate_mapping.json()["detail"].lower()


def test_template_inspection_returns_headers_without_persisting_sample(server, api, ws_url, org_id):
    ctx = Ctx(server, api, ws_url, org_id)
    response, _ = ctx.call(
        "POST",
        "/import-templates/inspect",
        files={"file": ("sample.csv", b"Posting Day,Entry Kind,Account Name\n2026-11-05,Journal,Rent\n", "text/csv")},
    )
    assert response.status_code == 200, response.text
    assert response.json()["file_format"] == "spreadsheet"
    assert response.json()["columns"] == ["Posting Day", "Entry Kind", "Account Name"]
    assert response.json()["sample_rows"][1] == ["2026-11-05", "Journal", "Rent"]
    listed, _ = ctx.call("GET", "/import-templates")
    assert listed.json() == []


def test_pdf_template_inspection_detects_table_headers_and_visible_labels(server, api, ws_url, org_id, monkeypatch):
    ctx = Ctx(server, api, ws_url, org_id)

    class Page:
        def extract_text(self):
            return "Invoice No: INV-42\nInvoice Date: 05-11-2026"

        def extract_tables(self):
            return [[["Txn Date", "Details", "Out", "In"], ["05-11-2026", "Rent", "100", ""]]]

    class Pdf:
        pages = [Page()]

        def __enter__(self):
            return self

        def __exit__(self, *_):
            return False

    monkeypatch.setitem(sys.modules, "pdfplumber", SimpleNamespace(open=lambda *_args, **_kwargs: Pdf()))
    response, _ = ctx.call(
        "POST",
        "/import-templates/inspect",
        files={"file": ("sample.pdf", b"%PDF-1.4 sample", "application/pdf")},
    )
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["file_format"] == "pdf"
    assert result["columns"] == ["Txn Date", "Details", "Out", "In"]
    assert any("Invoice No" in line for line in result["text_lines"])


def test_custom_invoice_pdf_template_matches_user_supplied_literal_labels(monkeypatch):
    pages = [
        SimpleNamespace(
            extract_text=lambda: "\n".join(
                [
                    "TAX INVOICE",
                    "Invoice Date: 05-11-2026",
                    "Voucher Type: Journal",
                    "Invoice No: INV-77",
                    "Debit Ledger: Rent",
                    "Debit Amount: Rs. 1,250.00",
                    "Credit Ledger: Cash",
                    "Credit Amount: 1,250.00",
                    "Description: Office rent",
                ]
            )
        )
    ]

    class Pdf:
        def __enter__(self):
            self.pages = pages
            return self

        def __exit__(self, *_):
            return False

    monkeypatch.setitem(sys.modules, "pdfplumber", SimpleNamespace(open=lambda *_args, **_kwargs: Pdf()))
    parsed = parse_invoice_pdf_template(
        b"%PDF-1.4",
        {
            "date": "Invoice Date:",
            "number": "Invoice No:",
            "narration": "Description:",
            "debit_ledger": "Debit Ledger:",
            "debit_amount": "Debit Amount:",
            "credit_ledger": "Credit Ledger:",
            "credit_amount": "Credit Amount:",
        },
        "sample",
        voucher_type="Journal",
    )
    assert len(parsed.vouchers) == 1
    draft = parsed.vouchers[0]
    assert draft.date.isoformat() == "2026-11-05"
    assert draft.voucher_type == "Journal" and draft.reference == "INV-77"
    assert draft.debit == draft.credit == 1250
    assert not draft.errors


def test_custom_pdf_invoice_template_runs_through_document_preview(server, api, ws_url, org_id, monkeypatch):
    ctx = Ctx(server, api, ws_url, org_id)
    pages = [
        SimpleNamespace(
            extract_text=lambda: "\n".join(
                [
                    "Invoice Date: 05-11-2026",
                    "Voucher Type: Journal",
                    "Debit Ledger: Rent",
                    "Debit Amount: 125.00",
                    "Credit Ledger: Cash",
                    "Credit Amount: 125.00",
                ]
            ),
            extract_tables=lambda: [],
        )
    ]

    class Pdf:
        def __enter__(self):
            self.pages = pages
            return self

        def __exit__(self, *_):
            return False

    monkeypatch.setitem(sys.modules, "pdfplumber", SimpleNamespace(open=lambda *_args, **_kwargs: Pdf()))
    template_response, _ = ctx.call(
        "POST",
        "/import-templates",
        json={
            "name": "Labeled PDF invoice",
            "kind": "invoice",
            "file_format": "pdf",
            "mapping": {
                "date": "Invoice Date:",
                "debit_ledger": "Debit Ledger:",
                "debit_amount": "Debit Amount:",
                "credit_ledger": "Credit Ledger:",
                "credit_amount": "Credit Amount:",
            },
        },
    )
    assert template_response.status_code == 201, template_response.text
    upload_response, _ = ctx.call(
        "POST",
        "/documents",
        files={"file": ("invoice.pdf", b"%PDF-1.4 sample", "application/pdf")},
    )
    assert upload_response.status_code == 201, upload_response.text
    preview, _ = ctx.call(
        "GET",
        f"/documents/{upload_response.json()['id']}/import/preview",
        params={"template_id": template_response.json()["id"], "voucher_type": "Journal"},
    )
    assert preview.status_code == 200, preview.text
    assert preview.json()["valid_count"] == 1
    assert preview.json()["vouchers"][0]["voucher_type"] == "Journal"


def test_custom_pdf_bank_template_reads_detected_table_columns(monkeypatch, tmp_path):
    from app.domains.bank_imports.tabular import parse_pdf_statement

    class Page:
        def extract_tables(self):
            return [[
                ["Posting Day", "Transaction Info", "Money Out", "Money In", "Funds"],
                ["2026-04-01", "UPI PAYMENT", "200", "", "800"],
                ["2026-04-02", "CLIENT PAYMENT", "", "500", "1300"],
            ]]

    class Pdf:
        pages = [Page()]

        def __enter__(self):
            return self

        def __exit__(self, *_):
            return False

    monkeypatch.setitem(sys.modules, "pdfplumber", SimpleNamespace(open=lambda *_args, **_kwargs: Pdf()))
    path = tmp_path / "statement.pdf"
    path.write_bytes(b"%PDF-1.4")
    result = parse_pdf_statement(
        path,
        {
            "date": "Posting Day",
            "narration": "Transaction Info",
            "debit": "Money Out",
            "credit": "Money In",
            "balance": "Funds",
        },
    )
    assert [row["debit"] for row in result["transactions"]] == ["200.00", "0.00"]
    assert [row["credit"] for row in result["transactions"]] == ["0.00", "500.00"]


def test_template_enters_platform_review_after_eleven_unique_successes(server, api, ws_url, org_id, monkeypatch):
    ctx = Ctx(server, api, ws_url, org_id)
    template = create_invoice_template(ctx)

    async def record_uses():
        from app.core.database import SessionLocal

        async with SessionLocal() as session:
            for index in range(10):
                assert await record_successful_use(
                    session, uuid.UUID(template["id"]), "document_import", uuid.uuid5(uuid.NAMESPACE_URL, f"doc-{index}")
                )
            assert not await record_successful_use(
                session, uuid.UUID(template["id"]), "document_import", uuid.uuid5(uuid.NAMESPACE_URL, "doc-0")
            )
            await session.commit()
            row = await session.get(ImportTemplate, uuid.UUID(template["id"]))
            assert row.successful_uses == 10
            assert row.review_status == "none"
            assert await record_successful_use(
                session, uuid.UUID(template["id"]), "document_import", uuid.uuid5(uuid.NAMESPACE_URL, "doc-10")
            )
            await session.commit()
            await session.refresh(row)
            assert row.successful_uses == 11
            assert row.review_status == "pending"

    asyncio.run(record_uses())

    from app.domains import billing

    monkeypatch.setattr(
        billing.router,
        "get_settings",
        lambda: SimpleNamespace(platform_admin_emails=["platform-admin@example.com"]),
    )
    db_exec(
        "UPDATE users SET email=:email WHERE id=:id",
        email="platform-admin@example.com",
        id=uid(api.get("/auth/me").json()["user"]["id"]),
    )
    queued = api.get("/admin/import-templates/reviews")
    assert queued.status_code == 200, queued.text
    assert [entry["id"] for entry in queued.json()] == [template["id"]]
    assert queued.json()[0]["successful_uses"] == 11

    reviewed = api.patch(
        f"/admin/import-templates/reviews/{template['id']}",
        json={"status": "approved", "note": "Promote after validation"},
    )
    assert reviewed.status_code == 200, reviewed.text
    assert reviewed.json()["review_status"] == "approved"
    assert reviewed.json()["review_note"] == "Promote after validation"


def test_inspect_uploaded_document_returns_spreadsheet_and_ocr_lines(server, api, ws_url, org_id):
    ctx = Ctx(server, api, ws_url, org_id)
    csv_bytes = (
        "Posting Day,Entry Kind,Bill Ref,Account Name,Money Out,Money In\n"
        "05-11-2026,Journal,JV-10,Rent,1250.00,\n"
    ).encode()
    uploaded_csv, _ = ctx.call(
        "POST",
        "/documents",
        files={"file": ("weird.csv", csv_bytes, "text/csv")},
    )
    assert uploaded_csv.status_code == 201, uploaded_csv.text

    inspected_csv, _ = ctx.call("POST", f"/import-templates/inspect-document/{uploaded_csv.json()['id']}")
    assert inspected_csv.status_code == 200, inspected_csv.text
    assert inspected_csv.json()["file_format"] == "spreadsheet"
    assert inspected_csv.json()["columns"] == ["Posting Day", "Entry Kind", "Bill Ref", "Account Name", "Money Out", "Money In"]

    png_bytes = b"\x89PNG\r\n\x1a\n" + b"0" * 32
    uploaded_img, _ = ctx.call(
        "POST",
        "/documents",
        files={"file": ("scan.png", png_bytes, "image/png")},
        data={"kind": "invoice"},
    )
    assert uploaded_img.status_code == 201, uploaded_img.text
    saved_ocr, _ = ctx.call(
        "PUT",
        f"/documents/{uploaded_img.json()['id']}/import/ocr",
        json={"pages": ["Voucher Type: Purchase\nInvoice Date: 12-11-2026\nAmount: 500.00"]},
    )
    assert saved_ocr.status_code == 200, saved_ocr.text

    inspected_ocr, _ = ctx.call("POST", f"/import-templates/inspect-document/{uploaded_img.json()['id']}")
    assert inspected_ocr.status_code == 200, inspected_ocr.text
    assert inspected_ocr.json()["file_format"] == "pdf"
    assert inspected_ocr.json()["text_lines"] == [
        "Voucher Type: Purchase",
        "Invoice Date: 12-11-2026",
        "Amount: 500.00",
    ]

    missing, _ = ctx.call("POST", f"/import-templates/inspect-document/{uuid.uuid4()}")
    assert missing.status_code == 404


def test_automatic_detection_applies_saved_invoice_templates_without_template_id(server, api, ws_url, org_id):
    ctx = Ctx(
        server,
        api,
        ws_url,
        org_id,
        masters={
            "ledger": [
                {"name": "Rent", "parent": "Current Assets"},
                {"name": "Cash", "parent": "Current Assets"},
                {"name": "Vendor X", "parent": "Sundry Creditors"},
                {"name": "Purchase Account", "parent": "Purchase Accounts"},
            ],
            "voucher_type": [
                {"name": "Journal", "parent": "", "numberingmethod": "Automatic", "isactive": "Yes"},
                {"name": "Purchase", "parent": "", "numberingmethod": "Automatic", "isactive": "Yes"},
            ],
        },
    )
    sheet_template = create_invoice_template(ctx)
    csv_bytes = (
        "Posting Day,Entry Kind,Bill Ref,Account Name,Money Out,Money In,Details\n"
        "05-11-2026,Journal,JV-25,Rent,950.00,,Auto matched rent\n"
        "05-11-2026,Journal,JV-25,Cash,,950.00,Auto matched rent\n"
    ).encode()
    uploaded_csv, _ = ctx.call(
        "POST",
        "/documents",
        files={"file": ("auto-detect.csv", csv_bytes, "text/csv")},
        data={"kind": "invoice"},
    )
    assert uploaded_csv.status_code == 201, uploaded_csv.text

    auto_csv_preview, _ = ctx.call(
        "GET",
        f"/documents/{uploaded_csv.json()['id']}/import/preview",
        params={"voucher_type": "Journal"},
    )
    assert auto_csv_preview.status_code == 200, auto_csv_preview.text
    csv_data = auto_csv_preview.json()
    assert csv_data["valid_count"] == 1
    assert csv_data["vouchers"][0]["reference"] == "JV-25"
    assert any(sheet_template["name"] in warning for warning in csv_data["warnings"])

    posted_csv, _ = ctx.call(
        "POST",
        f"/documents/{uploaded_csv.json()['id']}/import/post",
        json={"check_tally": False, "voucher_type": "Journal"},
    )
    assert posted_csv.status_code == 200, posted_csv.text
    assert posted_csv.json()["succeeded"] == 1

    pdf_template_res, _ = ctx.call(
        "POST",
        "/import-templates",
        json={
            "name": "Vendor X OCR format",
            "kind": "invoice",
            "file_format": "pdf",
            "mapping": {
                "date": "Billing Date",
                "number": "Doc Ref",
                "narration": "Remarks",
                "debit_ledger": "Charge Account",
                "debit_amount": "Charge Amount",
                "credit_ledger": "Payable To",
                "credit_amount": "Payable Amount",
            },
        },
    )
    assert pdf_template_res.status_code == 201, pdf_template_res.text

    png_bytes = b"\x89PNG\r\n\x1a\n" + b"0" * 32
    uploaded_img, _ = ctx.call(
        "POST",
        "/documents",
        files={"file": ("auto-ocr.png", png_bytes, "image/png")},
        data={"kind": "invoice"},
    )
    assert uploaded_img.status_code == 201, uploaded_img.text
    saved_ocr, _ = ctx.call(
        "PUT",
        f"/documents/{uploaded_img.json()['id']}/import/ocr",
        json={
            "pages": [
                "\n".join(
                    [
                        "Billing Date: 12-11-2026",
                        "Doc Ref: VX-88",
                        "Remarks: Monthly supplies",
                        "Charge Account: Purchase Account",
                        "Charge Amount: 500.00",
                        "Payable To: Vendor X",
                        "Payable Amount: 500.00",
                    ]
                )
            ]
        },
    )
    assert saved_ocr.status_code == 200, saved_ocr.text

    auto_pdf_preview, _ = ctx.call(
        "GET",
        f"/documents/{uploaded_img.json()['id']}/import/preview",
        params={"voucher_type": "Purchase"},
    )
    assert auto_pdf_preview.status_code == 200, auto_pdf_preview.text
    pdf_data = auto_pdf_preview.json()
    assert pdf_data["valid_count"] == 1
    assert pdf_data["vouchers"][0]["reference"] == "VX-88"
    assert any("Vendor X OCR format" in warning for warning in pdf_data["warnings"])


def test_saved_template_can_be_edited_and_deleted_with_duplicate_protection(server, api, ws_url, org_id):
    ctx = Ctx(server, api, ws_url, org_id)
    first = create_invoice_template(ctx)
    second_res, _ = ctx.call(
        "POST",
        "/import-templates",
        json={
            "name": "Second vendor sheet",
            "kind": "invoice",
            "file_format": "spreadsheet",
            "mapping": {
                "date": "Date",
                "ledger": "Party",
                "debit": "Debit",
                "credit": "Credit",
            },
        },
    )
    assert second_res.status_code == 201, second_res.text
    second = second_res.json()

    conflict_name, _ = ctx.call(
        "PATCH",
        f"/import-templates/{second['id']}",
        json={
            "name": "custom ledger export",
            "mapping": second["mapping"],
        },
    )
    assert conflict_name.status_code == 409

    conflict_mapping, _ = ctx.call(
        "PATCH",
        f"/import-templates/{second['id']}",
        json={
            "name": "Renamed second",
            "mapping": first["mapping"],
        },
    )
    assert conflict_mapping.status_code == 409

    updated, _ = ctx.call(
        "PATCH",
        f"/import-templates/{second['id']}",
        json={
            "name": "Updated vendor sheet",
            "mapping": {
                "date": "Txn Date",
                "number": "Invoice No",
                "ledger": "Party",
                "debit": "Debit",
                "credit": "Credit",
            },
        },
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["name"] == "Updated vendor sheet"
    assert updated.json()["mapping"]["number"] == "Invoice No"

    deleted, _ = ctx.call("DELETE", f"/import-templates/{second['id']}")
    assert deleted.status_code == 204
    listed, _ = ctx.call("GET", "/import-templates", params={"kind": "invoice"})
    assert [row["id"] for row in listed.json()] == [first["id"]]


def test_gst_pdf_template_parses_multiline_and_midline_e_tax_invoice(server, api, ws_url, org_id):
    from app.domains.documents.parsers import parse_invoice_pdf_template_text

    invoice_text = "\n".join(
        [
            "Version : 1.1 e-Tax Invoice Triplicate For Supplier",
            "FOOTWEAR (KLICK) INDIA PVT. LTD.",
            "Invoice Serial Number :26-27/LCRI-05574 Veh. No : GR No.5034848331 , Date:14/11/26 12:00:00 AM",
            "Invoice Date :02/11/26 Date & Time of Supply : PO No.: , Date:",
            "Details Of Receiver (billed to) Details of Consignee (Shipped to)",
            "SHIV SHANKAR TRADER -SENAPATI RIDDHI SIDDHI ENTERPRISE -IMPHAL",
            "Item Name : Footwear",
            "QTY Revis",
            "S.NDescription of QTY EX-FAC Dis Taxable SGS SGST CGST CGST IGST",
            "Size HSN Code (Pair Old Mrp ed TOTAL IGST TAX",
            "o. goods (Ctn) T c Value T % TAX % TAX %",
            ") Mrp",
            "1 G-ADVENTURE-22/ 6X9 M 64021990 1 16 1399 1399 744.00 11904. .00 11904.00 0.00 0.00 0.00 0.00 5.00 595.20",
            "1 BLK-DGR 00",
            "2 G-LFT-2101 BLK 5 M 64031990 1 12 1799 1799 972.00 11664. .00 11664.00 0.00 0.00 0.00 0.00 5.00 583.20",
            "00",
            "3 G-LFT-2101 BLK 6 M 64031990 1 12 1799 1799 972.00 11664. .00 11664.00 0.00 0.00 0.00 0.00 5.00 583.20",
            "00",
            "4 G-LFT-2101 BLK 7 M 64031990 1 12 1799 1799 972.00 11664. .00 11664.00 0.00 0.00 0.00 0.00 5.00 583.20",
            "00",
            "5 G-SNEAKER-3/1 6X9 M 64021990 1 24 849 849 472.00 11328. .00 11328.00 0.00 0.00 0.00 0.00 5.00 566.40",
            "WHT-BLK 00",
            "GRAND TOTAL 5 76 58224.00 58224.00 0.00 0.00 2911.20",
            "Invoice Value (in Words) Gross Total 58224.00",
            "Add CGST 0.00",
            "Add SGST 0.00",
            "Add IGST 2911.20",
            "Add/ Less Round off 0.20",
            "Amount (in words):Sixty One Thousand One Hundred Thirty Five only Invoice Total 61135.00",
            "Tax Description FOOTWEAR (KLICK) INDIA PVT. LTD.",
        ]
    )
    mapping = {
        "date": "Invoice Date",
        "number": "Invoice Serial Number",
        "narration": "Item Name",
        "party_name": "Tax Description",
        "taxable_amount": "Gross Total",
        "cgst_amount": "Add CGST",
        "sgst_amount": "Add SGST",
        "igst_amount": "Add IGST",
        "round_off": "Add/ Less Round off",
        "invoice_total": "Invoice Total",
    }

    ctx = Ctx(server, api, ws_url, org_id)
    saved, _ = ctx.call(
        "POST",
        "/import-templates",
        json={"name": "Footwear Klick GST PDF", "kind": "invoice", "file_format": "pdf", "mapping": mapping},
    )
    assert saved.status_code == 201, saved.text

    parsed = parse_invoice_pdf_template_text(invoice_text, mapping, "klick", voucher_type="Purchase")
    assert len(parsed.vouchers) == 1
    draft = parsed.vouchers[0]
    assert draft.errors == []
    assert draft.voucher_type == "Purchase"
    assert draft.date.isoformat() == "2026-11-02"
    assert draft.reference == "26-27/LCRI-05574"
    assert draft.party == "FOOTWEAR (KLICK) INDIA PVT. LTD."
    assert draft.narration == "Footwear"
    assert draft.invoice_total == 61135
    assert draft.debit == draft.credit
    assert [(line.ledger, line.is_debit, str(line.amount)) for line in draft.lines] == [
        ("Purchase Account", True, "58224.00"),
        ("Input IGST", True, "2911.20"),
        ("Round Off", False, "0.20"),
        ("FOOTWEAR (KLICK) INDIA PVT. LTD.", False, "61135.00"),
    ]
    assert [(item.stock_item, item.hsn_code, item.quantity, item.unit, str(item.amount)) for item in draft.inventory] == [
        ("G-ADVENTURE-22/1 BLK-DGR", "64021990", Decimal("16"), "PRS", "11904.00"),
        ("G-LFT-2101 BLK", "64031990", Decimal("12"), "PRS", "11664.00"),
        ("G-LFT-2101 BLK", "64031990", Decimal("12"), "PRS", "11664.00"),
        ("G-LFT-2101 BLK", "64031990", Decimal("12"), "PRS", "11664.00"),
        ("G-SNEAKER-3/1 WHT-BLK", "64021990", Decimal("24"), "PRS", "11328.00"),
    ]

    generic_parsed = parse_invoice_pdf_template_text(
        "\n".join(
            [
                "Bill Date: 10-12-2026",
                "Supplier: Beta Hardware",
                "1 Steel Bolts 73181500 10 Pcs 25.00 250.00",
                "2 Brass Nuts 73181600 5 Pcs 50.00 250.00",
                "Grand Total: 500.00",
            ]
        ),
        {"date": "Bill Date", "party_name": "Supplier", "invoice_total": "Grand Total"},
        "beta",
        voucher_type="Purchase",
    )
    assert generic_parsed.vouchers[0].errors == []
    assert [(item.stock_item, item.hsn_code, str(item.quantity), item.unit, str(item.amount)) for item in generic_parsed.vouchers[0].inventory] == [
        ("Steel Bolts", "73181500", "10", "Pcs", "250.00"),
        ("Brass Nuts", "73181600", "5", "Pcs", "250.00"),
    ]

    literal_parsed = parse_invoice_pdf_template_text(
        invoice_text,
        {
            "date": "Invoice Date",
            "party_name": "=FOOTWEAR (KLICK) INDIA PVT. LTD.",
            "invoice_total": "Invoice Total",
        },
        "klick",
        voucher_type="Purchase",
    )
    assert literal_parsed.vouchers[0].errors == []
    assert literal_parsed.vouchers[0].party == "FOOTWEAR (KLICK) INDIA PVT. LTD."


def test_multipage_single_bill_and_multibill_pdf_templates():
    from app.domains.documents.parsers import _merge_wrapped_invoice_lines, parse_invoice_pdf_template_pages
    from app.domains.import_templates import _sample_text_lines

    long_lines = [f"Line {i}" for i in range(1, 141)]
    sampled = _sample_text_lines(long_lines)
    assert sampled[0] == "Line 1"
    assert sampled[-1] == "Line 140"
    assert "... (middle lines omitted) ..." in sampled

    mapping = {
        "date": "Bill Date",
        "number": "Bill No",
        "party_name": "=Acme Distributors",
        "taxable_amount": "Taxable",
        "igst_amount": "IGST",
        "invoice_total": "Grand Total",
    }

    # Case 1: 1 bill spanning 3 pages (header on page 1, continuation items on page 2, totals on page 3)
    single_bill_3_pages = [
        "Bill Date: 05-11-2026\nBill No: B-100\n1 Item One 73181500 2 Pcs 100.00 200.00",
        "2 Item Two 73181600 3 Pcs 100.00 300.00",
        "Taxable: 500.00\nIGST: 90.00\nGrand Total: 590.00",
    ]
    res_single = parse_invoice_pdf_template_pages(single_bill_3_pages, mapping, "multi1", voucher_type="Purchase")
    assert len(res_single.vouchers) == 1
    assert res_single.vouchers[0].errors == []
    assert res_single.vouchers[0].reference == "B-100"
    assert res_single.vouchers[0].invoice_total == Decimal("590.00")
    assert [i.stock_item for i in res_single.vouchers[0].inventory] == ["Item One", "Item Two"]

    # Case 2: Multiple bills of the same format across 4 pages (Bill 1 on pages 1-2, Bill 2 on page 3, Bill 3 on page 4)
    multi_bill_4_pages = [
        "Bill Date: 05-11-2026\nBill No: B-101\n1 Item A 73181500 2 Pcs 100.00 200.00",
        "Bill Date: 05-11-2026\nBill No: B-101\n2 Item B 73181600 1 Pcs 300.00 300.00\nTaxable: 500.00\nIGST: 90.00\nGrand Total: 590.00",
        "Bill Date: 06-11-2026\nBill No: B-102\n1 Item C 73181700 4 Pcs 50.00 200.00\nTaxable: 200.00\nIGST: 36.00\nGrand Total: 236.00",
        "Bill Date: 07-11-2026\nBill No: B-103\n1 Item D 73181800 5 Pcs 100.00 500.00\nTaxable: 500.00\nIGST: 90.00\nGrand Total: 590.00",
    ]
    res_multi = parse_invoice_pdf_template_pages(multi_bill_4_pages, mapping, "multi3", voucher_type="Purchase")
    assert len(res_multi.vouchers) == 3
    assert all(v.errors == [] for v in res_multi.vouchers)
    assert [(v.reference, v.date.isoformat(), v.invoice_total, [i.stock_item for i in v.inventory]) for v in res_multi.vouchers] == [
        ("B-101", "2026-11-05", Decimal("590.00"), ["Item A", "Item B"]),
        ("B-102", "2026-11-06", Decimal("236.00"), ["Item C"]),
        ("B-103", "2026-11-07", Decimal("590.00"), ["Item D"]),
    ]

    # Case 2b: Same (date, invoice number) merges into the same invoice even if another bill sits between pages,
    # while same invoice number on a different date stays separate.
    keyed_pages = [
        "Bill Date: 05-11-2026\nBill No: B-201\n1 First Part 73181500 2 Pcs 100.00 200.00",
        "Bill Date: 05-11-2026\nBill No: B-202\n1 Other Bill 73181700 1 Pcs 150.00 150.00\nTaxable: 150.00\nIGST: 27.00\nGrand Total: 177.00",
        "Bill Date: 05-11-2026\nBill No: B-201\n2 Second Part 73181600 1 Pcs 300.00 300.00\nTaxable: 500.00\nIGST: 90.00\nGrand Total: 590.00",
        "Bill Date: 06-11-2026\nBill No: B-201\n1 Next Day Same No 73181800 1 Pcs 100.00 100.00\nTaxable: 100.00\nIGST: 18.00\nGrand Total: 118.00",
    ]
    res_keyed = parse_invoice_pdf_template_pages(keyed_pages, mapping, "keyed", voucher_type="Purchase")
    assert [(v.reference, v.date.isoformat(), v.invoice_total, [i.stock_item for i in v.inventory]) for v in res_keyed.vouchers] == [
        ("B-201", "2026-11-05", Decimal("590.00"), ["First Part", "Second Part"]),
        ("B-202", "2026-11-05", Decimal("177.00"), ["Other Bill"]),
        ("B-201", "2026-11-06", Decimal("118.00"), ["Next Day Same No"]),
    ]

    # Case 3: layout=True wrapped decimal (.00 on continuation line alongside description suffix)
    layout_lines = _merge_wrapped_invoice_lines(
        "EX-FACT TOTAL Dis\nIGST TAX\n"
        "1  G-ADVENTURE-22/  6X10 M  64021990  1  16  1399  1399  744.00  11904  .00  11904.00  0.00  0.00  0.00  0.00  5.00  595.20\n"
        "   BLK-DGR                                                      .00"
    )
    assert any("G-ADVENTURE-22/BLK-DGR" in line and "11904.00  .00  11904.00" in line for line in layout_lines)


def _build_minimal_pdf(pages_lines: list[list[str]]) -> bytes:
    """Build a valid multi-page Helvetica PDF from plain text lines without external deps."""
    def _pdf_escape(text: str) -> str:
        return text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")

    objects: list[bytes] = []
    # 1: Catalog, 2: Pages, 3: Font (Helvetica)
    page_ids: list[int] = []
    next_id = 4
    page_objs: list[tuple[int, int, bytes]] = []
    for lines in pages_lines:
        content_ops = ["BT", "/F1 8 Tf", "36 800 Td", "11 TL"]
        for i, line in enumerate(lines):
            if i == 0:
                content_ops.append(f"({_pdf_escape(line)}) Tj")
            else:
                content_ops.append(f"T* ({_pdf_escape(line)}) Tj")
        content_ops.append("ET")
        stream_bytes = "\n".join(content_ops).encode("latin-1", "replace")
        content_id = next_id
        page_id = next_id + 1
        next_id += 2
        page_ids.append(page_id)
        page_objs.append((page_id, content_id, stream_bytes))

    kids = " ".join(f"{pid} 0 R" for pid in page_ids)
    objects.append(b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n")
    objects.append(f"2 0 obj\n<< /Type /Pages /Kids [{kids}] /Count {len(page_ids)} >>\nendobj\n".encode())
    objects.append(
        b"3 0 obj\n<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>\nendobj\n"
    )
    for page_id, content_id, stream_bytes in page_objs:
        objects.append(
            f"{content_id} 0 obj\n<< /Length {len(stream_bytes)} >>\nstream\n".encode()
            + stream_bytes
            + b"\nendstream\nendobj\n"
        )
        objects.append(
            f"{page_id} 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 842] "
            f"/Resources << /Font << /F1 3 0 R >> >> /Contents {content_id} 0 R >>\nendobj\n".encode()
        )

    out = bytearray(b"%PDF-1.4\n")
    offsets: list[int] = [0]
    for obj in objects:
        offsets.append(len(out))
        out.extend(obj)
    xref_pos = len(out)
    out.extend(f"xref\n0 {len(offsets)}\n0000000000 65535 f \n".encode())
    for off in offsets[1:]:
        out.extend(f"{off:010d} 00000 n \n".encode())
    out.extend(
        f"trailer\n<< /Size {len(offsets)} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode()
    )
    return bytes(out)


def test_multipage_5page_3bill_footwear_and_auto_detect_http_flow(server, api, ws_url, org_id):
    def make_header(bill_no: str, bill_date: str, ex_fac_hdr: str) -> list[str]:
        return [
            "Version : 1.1 e-Tax Invoice Triplicate For Supplier",
            "FOOTWEAR (KLICK) INDIA PVT. LTD.",
            f"Invoice Serial Number :{bill_no} Veh. No : GR No.1 , Date:14/11/26 12:00:00 AM",
            f"Invoice Date :{bill_date} Place OF Supply :SENAPATI, Manipur",
            "Details Of Receiver (billed to) Details of Consignee (Shipped to)",
            "SHIV SHANKAR TRADER -SENAPATI RIDDHI SIDDHI ENTERPRISE -IMPHAL",
            f"S.N Description of Size HSN Code QTY QTY Old Mrp Revised {ex_fac_hdr} Dis Taxable SGST SGST CGST CGST IGST IGST TAX",
        ]

    # 32 items for LCRI-05585 across 3 pages (including wrapped .00 and glued 7992.000.00 on page 3)
    bill2_items_p1 = [
        line
        for n in range(1, 16)
        for line in (
            f"{n} G-PUNCH-{n} 6X10 M 64021990 1 24 749 749 416.00 9984. .00 9984.00 0.00 0.00 0.00 0.00 5.00 499.20",
            f"CLR-{n} 00",
        )
    ]
    bill2_items_p2 = [
        line
        for n in range(16, 31)
        for line in (
            f"{n} G-SONIC-{n} 6X10 M 64021990 1 16 1399 1399 744.00 11904 .00 11904.00 0.00 0.00 0.00 0.00 5.00 595.20",
            f"WHT-{n} .00",
        )
    ]
    # 15 * 9984 + 15 * 11904 + 2 * 6624 = 149760 + 178560 + 13248 = 341568 -> IGST 5% = 17078.40, + round off 0.60 = 358647.00
    bill2_items_p3 = [
        "31 G-ZARA-1/1 F.BLK 5X8 L 64021990 1 24 599 599 276.00 6624.00 .00 6624.000.00 0.00 0.00 0.00 5.00 331.20",
        "32 G-ZARA-1/1 ROSE-GLD 5X8 L 64021990 1 24 599 599 276.00 6624.00 .00 6624.000.00 0.00 0.00 0.00 5.00 331.20",
        "GRAND TOTAL 33 768 341568.00 341568.00 0.00 0.00 17078.40",
        "Invoice Value (in Words) Gross Total 341568.00",
        "Add IGST 17078.40",
        "Add/ Less Round off 0.60",
        "Invoice Total 358647.00",
    ]

    bill1_lines = make_header("26-27/LCRI-05574", "02/11/26", "EX-FAC")
    for n in range(1, 6):
        bill1_lines.append(
            f"{n} G-SNEAKER-{n} 6X9 M 64021990 1 24 849 849 472.00 11328. .00 11328.00 0.00 0.00 0.00 0.00 5.00 566.40"
        )
        bill1_lines.append(f"CLR-{n} 00")
    bill1_lines.extend(
        [
            "GRAND TOTAL 5 120 56640.00 56640.00 0.00 0.00 2832.00",
            "Gross Total 56640.00",
            "Add IGST 2832.00",
            "Add/ Less Round off 0.00",
            "Invoice Total 59472.00",
        ]
    )

    bill3_lines = make_header("26-27/LCRI-05609", "03/11/26", "EX-FACTTOTAL")
    for n in range(1, 5):
        bill3_lines.append(
            f"{n} G-ATOM-{n} 6X10 M 64021990 1 16 1399 1399 744.00 11904 .00 11904.00 0.00 0.00 0.00 0.00 5.00 595.20"
        )
        bill3_lines.append(f"BLK-{n} .00")
    bill3_lines.extend(
        [
            "GRAND TOTAL 4 64 47616.00 47616.00 0.00 0.00 2380.80",
            "Gross Total 47616.00",
            "Add IGST 2380.80",
            "Add/ Less Round off 0.20",
            "Invoice Total 49997.00",
        ]
    )

    pdf_5_pages = _build_minimal_pdf(
        [
            bill1_lines,
            make_header("26-27/LCRI-05585", "02/11/26", "EX-FACTTOTAL") + bill2_items_p1,
            make_header("26-27/LCRI-05585", "02/11/26", "EX-FACTTOTAL") + bill2_items_p2,
            make_header("26-27/LCRI-05585", "02/11/26", "EX-FAC") + bill2_items_p3,
            bill3_lines,
        ]
    )

    stock_names = (
        [f"G-SNEAKER-{n} CLR-{n}" for n in range(1, 6)]
        + [f"G-PUNCH-{n} CLR-{n}" for n in range(1, 16)]
        + [f"G-SONIC-{n} WHT-{n}" for n in range(16, 31)]
        + ["G-ZARA-1/1 F.BLK", "G-ZARA-1/1 ROSE-GLD"]
        + [f"G-ATOM-{n} BLK-{n}" for n in range(1, 5)]
        + ["Copper Wire", "Brass Fitting", "Steel Pipe"]
    )
    ctx = Ctx(
        server,
        api,
        ws_url,
        org_id,
        masters={
            "ledger": [
                {"name": "FOOTWEAR (KLICK) INDIA PVT. LTD.", "parent": "Sundry Creditors"},
                {"name": "Acme Distributors", "parent": "Sundry Creditors"},
                {"name": "Purchase Account", "parent": "Purchase Accounts"},
                {"name": "Input IGST", "parent": "Duties & Taxes"},
                {"name": "Round Off", "parent": "Indirect Expenses"},
            ],
            "voucher_type": [
                {"name": "Purchase", "parent": "", "numberingmethod": "Automatic", "isactive": "Yes"},
            ],
            "stock_item": [{"name": name} for name in stock_names],
            "unit": [{"name": "PRS"}, {"name": "Pcs"}],
        },
    )

    upload_5p, _ = ctx.call(
        "POST",
        "/documents",
        files={"file": ("test_5p_3bills.pdf", pdf_5_pages, "application/pdf")},
        data={"kind": "invoice"},
    )
    assert upload_5p.status_code == 201, upload_5p.text
    doc_5p_id = upload_5p.json()["id"]

    inspected_5p, _ = ctx.call("POST", f"/import-templates/inspect-document/{doc_5p_id}")
    assert inspected_5p.status_code == 200, inspected_5p.text
    assert inspected_5p.json()["file_format"] == "pdf"
    assert any("Invoice Serial Number" in line for line in inspected_5p.json()["text_lines"])

    tmpl_5p, _ = ctx.call(
        "POST",
        "/import-templates",
        json={
            "name": "Footwear 5p Multi-Bill",
            "kind": "invoice",
            "file_format": "pdf",
            "mapping": {
                "date": "Invoice Date :",
                "number": "Invoice Serial Number :",
                "party_name": "=FOOTWEAR (KLICK) INDIA PVT. LTD.",
                "taxable_amount": "Gross Total",
                "igst_amount": "Add IGST",
                "round_off": "Add/ Less Round off",
                "invoice_total": "Invoice Total",
            },
        },
    )
    assert tmpl_5p.status_code == 201, tmpl_5p.text
    tmpl_5p_id = tmpl_5p.json()["id"]

    preview_5p, _ = ctx.call(
        "GET",
        f"/documents/{doc_5p_id}/import/preview",
        params={"template_id": tmpl_5p_id, "voucher_type": "Purchase"},
    )
    assert preview_5p.status_code == 200, preview_5p.text
    p5_data = preview_5p.json()
    assert p5_data["valid_count"] == 3, p5_data
    assert p5_data["error_count"] == 0, p5_data["vouchers"]
    assert [(v["reference"], len(v["inventory"]), v["errors"]) for v in p5_data["vouchers"]] == [
        ("26-27/LCRI-05574", 5, []),
        ("26-27/LCRI-05585", 32, []),
        ("26-27/LCRI-05609", 4, []),
    ]

    posted_5p, _ = ctx.call(
        "POST",
        f"/documents/{doc_5p_id}/import/post",
        json={"template_id": tmpl_5p_id, "check_tally": False, "voucher_type": "Purchase"},
    )
    assert posted_5p.status_code == 200, posted_5p.text
    assert posted_5p.json()["succeeded"] == 3, posted_5p.json()

    # Also test automatic template detection WITHOUT passing template_id on a multi-page unsupported format
    custom_pdf = _build_minimal_pdf(
        [
            [
                "Vendor Ref: Acme Distributors",
                "Doc Date: 08-11-2026",
                "Doc Serial: ACME-900",
                "1 Copper Wire 74081990 2 Pcs 100.00 200.00",
            ],
            [
                "Vendor Ref: Acme Distributors",
                "Doc Date: 08-11-2026",
                "Doc Serial: ACME-900",
                "2 Brass Fitting 74122019 3 Pcs 100.00 300.00",
                "Subtotal Value: 500.00",
                "IGST Charged: 90.00",
                "Net Payable: 590.00",
            ],
            [
                "Vendor Ref: Acme Distributors",
                "Doc Date: 09-11-2026",
                "Doc Serial: ACME-901",
                "1 Steel Pipe 73063090 4 Pcs 50.00 200.00",
                "Subtotal Value: 200.00",
                "IGST Charged: 36.00",
                "Net Payable: 236.00",
            ],
        ]
    )
    custom_tmpl, _ = ctx.call(
        "POST",
        "/import-templates",
        json={
            "name": "Acme Multi-Page Bill",
            "kind": "invoice",
            "file_format": "pdf",
            "mapping": {
                "date": "Doc Date:",
                "number": "Doc Serial:",
                "party_name": "Vendor Ref:",
                "taxable_amount": "Subtotal Value:",
                "igst_amount": "IGST Charged:",
                "invoice_total": "Net Payable:",
            },
        },
    )
    assert custom_tmpl.status_code == 201, custom_tmpl.text

    upload_custom, _ = ctx.call(
        "POST",
        "/documents",
        files={"file": ("acme-multi.pdf", custom_pdf, "application/pdf")},
        data={"kind": "invoice"},
    )
    assert upload_custom.status_code == 201, upload_custom.text
    custom_doc_id = upload_custom.json()["id"]

    # Preview WITHOUT template_id -> must auto-detect "Acme Multi-Page Bill"
    auto_preview, _ = ctx.call(
        "GET",
        f"/documents/{custom_doc_id}/import/preview",
        params={"voucher_type": "Purchase"},
    )
    assert auto_preview.status_code == 200, auto_preview.text
    ap = auto_preview.json()
    assert ap["valid_count"] == 2, ap
    assert [(v["reference"], len(v["inventory"]), v["errors"]) for v in ap["vouchers"]] == [
        ("ACME-900", 2, []),
        ("ACME-901", 1, []),
    ]
    assert any("Acme Multi-Page Bill" in w for w in ap["warnings"])

    auto_post, _ = ctx.call(
        "POST",
        f"/documents/{custom_doc_id}/import/post",
        json={"check_tally": False, "voucher_type": "Purchase"},
    )
    assert auto_post.status_code == 200, auto_post.text
    assert auto_post.json()["succeeded"] == 2


def test_app_excel_templates_purchase_detection_and_gst_dash_placeholder():
    from pathlib import Path
    from app.domains.documents.parsers import parse_sheet

    root = Path(__file__).resolve().parents[3]
    vouchers_dir = root / "apps" / "web" / "public" / "templates" / "vouchers"
    expected_types = {
        "credit-note-itemized.xlsx": "Credit Note",
        "credit-note-non-itemized.xlsx": "Credit Note",
        "debit-note-itemized.xlsx": "Debit Note",
        "debit-note-non-itemized.xlsx": "Debit Note",
        "journal.xlsx": "Journal",
        "purchase-itemized.xlsx": "Purchase",
        "purchase-non-itemized.xlsx": "Purchase",
        "sales-itemized.xlsx": "Sales",
        "sales-non-itemized.xlsx": "Sales",
    }
    for filename, expected_type in expected_types.items():
        path = vouchers_dir / filename
        parsed = parse_sheet(path.read_bytes(), filename, None, "DemoCo", import_gst_return=True)
        assert len(parsed.vouchers) == 2, filename
        assert all(v.voucher_type == expected_type for v in parsed.vouchers), (filename, [v.voucher_type for v in parsed.vouchers])
        assert all(not v.errors for v in parsed.vouchers), (filename, [v.errors for v in parsed.vouchers])

    from io import BytesIO
    from openpyxl import Workbook

    wb_dash = Workbook()
    ws_dash = wb_dash.active
    ws_dash.append(["GSTR1_B2B", "B2B"])
    ws_dash.append(["Invoice No.", "Customer Name", "GSTIN", "Invoice Date", "Invoice Value", "Taxable value", "IGST", "Central Tax", "State Tax"])
    ws_dash.append(["-", "-", "-", "-", "-", "-", "-", "-", "-"])
    dash_buf = BytesIO()
    wb_dash.save(dash_buf)
    parsed_dash = parse_sheet(dash_buf.getvalue(), "gstr1-dash-placeholder.xlsx", "Sales", "DemoCo", import_gst_return=True)
    assert not any(v.errors for v in parsed_dash.vouchers), [v.errors for v in parsed_dash.vouchers]


def test_all_website_gst_purchase_and_sales_templates_parse_cleanly():
    from pathlib import Path
    from app.domains.documents.parsers import parse_sheet

    templates_root = Path(__file__).resolve().parents[3] / "apps" / "web" / "public" / "templates"
    for folder_name, expected_type, min_count in (
        ("gst-purchases", "Purchase", 33),
        ("gst-sell", "Sales", 30),
    ):
        files = sorted((templates_root / folder_name).iterdir())
        assert len(files) >= min_count, folder_name
        for path in files:
            parsed = parse_sheet(path.read_bytes(), path.name, None, "DemoCo", import_gst_return=True)
            assert len(parsed.vouchers) >= 2, (folder_name, path.name, parsed.warnings)
            assert all(not v.errors for v in parsed.vouchers), (folder_name, path.name, [v.errors for v in parsed.vouchers])
            assert all(v.voucher_type == expected_type for v in parsed.vouchers), (
                folder_name,
                path.name,
                [v.voucher_type for v in parsed.vouchers],
            )






