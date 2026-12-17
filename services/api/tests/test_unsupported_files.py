"""Platform admin capture, listing, download, status updates, and deletion for unsupported files."""

import os
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from app.core.config import get_settings
from app.domains.bank_imports import engine
from tests.conftest import db_exec, uid
from tests.test_bridge_integration import setup_company
from tests.test_reads_masters_vouchers import Ctx

PDF = b"%PDF-1.4\n1 0 obj<<>>endobj\n%%EOF\n"


@pytest.fixture(autouse=True)
def isolated_storage(tmp_path, monkeypatch):
    monkeypatch.setattr(get_settings(), "documents_dir", str(tmp_path / "docs"))
    monkeypatch.setattr(get_settings(), "unsupported_files_dir", str(tmp_path / "unsupported"))
    return tmp_path


@pytest.fixture(autouse=True)
def active_upload_plan(api, org_id):
    db_exec(
        "UPDATE organization_subscriptions SET status='active', expires_at=:expires_at WHERE organization_id=:org_id",
        expires_at=(datetime.now(timezone.utc) + timedelta(days=28)).isoformat(),
        org_id=uid(org_id),
    )


def _enable_platform_admin(api):
    settings = get_settings()
    prev = settings.platform_admin_emails
    email = api.get("/auth/me").json()["user"]["email"]
    settings.platform_admin_emails = [email]
    return settings, prev, email


def test_unsupported_files_require_platform_admin(api):
    fake_id = uuid.uuid4()
    assert api.get("/admin/unsupported-files").status_code == 403
    assert api.get(f"/admin/unsupported-files/{fake_id}/download").status_code == 403
    assert api.patch(f"/admin/unsupported-files/{fake_id}", json={"status": "resolved"}).status_code == 403
    assert api.delete(f"/admin/unsupported-files/{fake_id}").status_code == 403


def test_unsupported_invoice_is_captured_deduped_downloaded_resolved_and_deleted(server, api, ws_url, org_id, isolated_storage):
    ctx = Ctx(server, api, ws_url, org_id)
    bad_pdf = b"%PDF-1.4\n% Unrecognized vendor invoice format\n"
    up, _ = ctx.call("POST", "/documents", files={"file": ("unknown_vendor.pdf", bad_pdf)}, data={"kind": "invoice"})
    assert up.status_code == 201, up.text
    doc_id = up.json()["id"]

    p1, _ = ctx.call("GET", f"/documents/{doc_id}/import/preview")
    assert p1.status_code == 422, p1.text

    # Retrying the same unsupported file increments occurrences instead of duplicating open rows.
    p2, _ = ctx.call("GET", f"/documents/{doc_id}/import/preview")
    assert p2.status_code == 422, p2.text

    settings, prev, admin_email = _enable_platform_admin(api)
    try:
        listed = api.get("/admin/unsupported-files?status=open")
        assert listed.status_code == 200, listed.text
        items = listed.json()
        assert len(items) == 1
        item = items[0]
        assert item["source"] == "invoice"
        assert item["filename"] == "unknown_vendor.pdf"
        assert item["occurrences"] == 2
        assert item["status"] == "open"
        assert item["organization_name"]
        assert item["company_name"]
        assert item["reported_by"]

        dl = api.get(f"/admin/unsupported-files/{item['id']}/download")
        assert dl.status_code == 200
        assert dl.content == bad_pdf
        assert dl.headers.get("x-content-type-options") == "nosniff"
        assert "unknown_vendor.pdf" in (dl.headers.get("content-disposition") or "")

        res = api.patch(f"/admin/unsupported-files/{item['id']}", json={"status": "resolved"})
        assert res.status_code == 200, res.text
        assert res.json()["status"] == "resolved"
        assert res.json()["resolved_by"] == admin_email

        assert api.get("/admin/unsupported-files?status=open").json() == []
        resolved_items = api.get("/admin/unsupported-files?status=resolved").json()
        assert len(resolved_items) == 1

        reopened = api.patch(f"/admin/unsupported-files/{item['id']}", json={"status": "open"})
        assert reopened.status_code == 200
        assert reopened.json()["status"] == "open"
        assert reopened.json()["resolved_at"] is None

        deleted = api.delete(f"/admin/unsupported-files/{item['id']}")
        assert deleted.status_code == 204
        assert api.get("/admin/unsupported-files?status=all").json() == []
        assert list((isolated_storage / "unsupported").iterdir()) == []
    finally:
        settings.platform_admin_emails = prev


def test_failed_bank_statement_captures_copy_before_transient_cleanup(server, api, ws_url, org_id, monkeypatch, isolated_storage):
    _, _, cid = setup_company(server, api, ws_url, org_id)

    class IncorrectPasswordError(Exception):
        pass

    current_exc = {"exc": ValueError("Unsupported bank layout")}

    def fake_process(path, bank_key, pdf_password):
        assert Path(path).exists()
        raise current_exc["exc"]

    monkeypatch.setattr(engine, "is_available", lambda: True)
    monkeypatch.setattr(engine, "supported_banks", lambda: [{"key": "HDFC", "label": "HDFC Bank", "default_ledger": "Suspense"}])
    monkeypatch.setattr(engine, "process_statement", fake_process)

    stmt_bytes = b"%PDF-1.4\n% Custom bank statement format\n"
    r = api.post(
        f"/companies/{cid}/bank-imports",
        files={"file": ("unknown_bank.pdf", stmt_bytes, "application/pdf")},
    )
    assert r.status_code == 202, r.text
    imp_id = r.json()["id"]

    for _ in range(100):
        detail = api.get(f"/companies/{cid}/bank-imports/{imp_id}").json()
        if detail["status"] == "FAILED":
            break
        time.sleep(0.05)
    assert detail["status"] == "FAILED"
    assert not list(Path(os.environ["TALLYENTRY_BANK_IMPORT_DIR"]).glob("*"))

    # Wrong PDF password should NOT be captured as an unsupported bank format.
    current_exc["exc"] = IncorrectPasswordError("bad password")
    r_pw = api.post(
        f"/companies/{cid}/bank-imports",
        files={"file": ("locked_bank.pdf", b"%PDF-1.4\n% encrypted\n", "application/pdf")},
    )
    assert r_pw.status_code == 202, r_pw.text
    pw_id = r_pw.json()["id"]
    for _ in range(100):
        d2 = api.get(f"/companies/{cid}/bank-imports/{pw_id}").json()
        if d2["status"] == "FAILED":
            break
        time.sleep(0.05)
    assert d2["status"] == "FAILED"

    settings, prev, _ = _enable_platform_admin(api)
    try:
        items = api.get("/admin/unsupported-files?status=open").json()
        assert len(items) == 1
        assert items[0]["source"] == "bank_statement"
        assert items[0]["filename"] == "unknown_bank.pdf"
        dl = api.get(f"/admin/unsupported-files/{items[0]['id']}/download")
        assert dl.status_code == 200
        assert dl.content == stmt_bytes
    finally:
        settings.platform_admin_emails = prev
