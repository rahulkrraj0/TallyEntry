import asyncio
import sys
from datetime import datetime, timedelta, timezone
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
                "type": "Entry Kind",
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
    preview, _ = ctx.call(
        "GET",
        f"/documents/{uploaded.json()['id']}/import/preview",
        params={"template_id": template["id"]},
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
        json={"template_id": template["id"]},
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
            "mapping": {"date": "Same", "type": "Same", "ledger": "Ledger", "debit": "Dr", "credit": "Cr"},
        },
    )
    assert malformed.status_code == 422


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
            "type": "Voucher Type:",
            "number": "Invoice No:",
            "narration": "Description:",
            "debit_ledger": "Debit Ledger:",
            "debit_amount": "Debit Amount:",
            "credit_ledger": "Credit Ledger:",
            "credit_amount": "Credit Amount:",
        },
        "sample",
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
                "type": "Voucher Type:",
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
        params={"template_id": template_response.json()["id"]},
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
