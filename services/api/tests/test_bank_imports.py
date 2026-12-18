"""Bank statement import end to end: upload -> review -> post -> Bridge, with the engine stubbed at its API boundary."""

import asyncio
import os
import uuid
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import httpx
import pytest

from app.domains.bank_imports import engine
from tests.conftest import db_exec, uid
from tests.fake_bridge import FakeBridge
from tests.test_bridge_integration import run, setup_company

LEDGERS = [("HDFC Bank", "Bank Accounts"), ("Office Rent", "Indirect Expenses"), ("Sales", "Sales Accounts"), ("Suspense", "Suspense A/c")]


def statement(**over):
    """What the engine returns: 1000 opening; -200, +5000, -300 -> 5500."""
    rows = [
        ("2026-04-01", "UPI/ABC TRADERS", "200.00", "0.00", "800.00"),
        ("2026-04-02", "NEFT SALARY CLIENT", "0.00", "5000.00", "5800.00"),
        ("2026-04-03", "ATM WDL", "300.00", "0.00", "5500.00"),
    ]
    res = {
        "detected_bank": "HDFC", "bank_label": "HDFC Bank", "opening_balance": "1000.00", "closing_balance": "5500.00",
        "warnings": ["Page 2 was scanned"],
        "transactions": [
            {"date": d, "narration": n, "debit": db, "credit": cr, "running_balance": rb, "ledger_name": "Suspense",
             "cheque_reference": None, "confidence_status": "needs_review", "validation_messages": []}
            for d, n, db, cr, rb in rows
        ],
    }
    res.update(over)
    return res


@pytest.fixture(autouse=True)
def stub_engine(monkeypatch):
    state = {"result": statement(), "seen_password": None}

    def fake_process(path, bank_key, pdf_password):
        state["seen_password"] = pdf_password
        assert Path(path).exists()
        r = state["result"]
        if isinstance(r, Exception):
            raise r
        return r

    monkeypatch.setattr(engine, "is_available", lambda: True)
    monkeypatch.setattr(engine, "supported_banks", lambda: [{"key": "HDFC", "label": "HDFC Bank", "default_ledger": "Suspense"}])
    monkeypatch.setattr(engine, "process_statement", fake_process)
    return state


@pytest.fixture(autouse=True)
def active_upload_plan(api, org_id):
    db_exec(
        "UPDATE organization_subscriptions SET status='active', expires_at=:expires_at WHERE organization_id=:org_id",
        expires_at=(datetime.now(timezone.utc) + timedelta(days=28)).isoformat(),
        org_id=uid(org_id),
    )


def pdf(tag=None) -> bytes:
    return b"%PDF-1.4\n% " + (tag or uuid.uuid4().hex).encode() + b"\n"


def upload(api, company_id, content=None, name="stmt.pdf", **form):
    return api.post(f"/companies/{company_id}/bank-imports", files={"file": (name, content if content is not None else pdf(), "application/pdf")}, data=form)


def wait_ready(api, company_id, import_id, want="READY"):
    for _ in range(100):
        d = api.get(f"/companies/{company_id}/bank-imports/{import_id}").json()
        if d["status"] == want:
            return d
        import time; time.sleep(0.05)
    raise AssertionError(f"import never became {want}: {d}")


def ready_import(api, company_id, **form):
    r = upload(api, company_id, **form)
    assert r.status_code == 202, r.text
    return wait_ready(api, company_id, r.json()["id"])


def approve_all(api, company_id, detail, ledger="Office Rent"):
    ids = [t["id"] for t in detail["transactions"]]
    r = api.post(f"/companies/{company_id}/bank-imports/{detail['id']}/transactions/bulk",
                 json={"transaction_ids": ids, "ledger_name": ledger, "review_status": "APPROVED"})
    assert r.status_code == 200, r.text
    return r.json()


# --------------------------------------------------------------- upload + extraction

def test_upload_extracts_a_draft_and_deletes_the_file(server, api, ws_url, org_id, stub_engine):
    _, _, cid = setup_company(server, api, ws_url, org_id)
    d = ready_import(api, cid, pdf_password="s3cret")
    assert d["detected_bank"] == "HDFC" and d["counts"]["total"] == 3 and d["counts"]["pending"] == 3
    assert d["balance_check"]["ok"] is True and d["balance_check"]["rows_checked"] == 3
    assert [t["debit"] for t in d["transactions"]] == ["200.00", "0.00", "300.00"]  # money is a string, never a float
    assert all(t["review_status"] == "PENDING" for t in d["transactions"])
    assert stub_engine["seen_password"] == "s3cret"
    assert "s3cret" not in str(d)  # the password is never returned
    assert not list(Path(os.environ["TALLYENTRY_BANK_IMPORT_DIR"]).glob("*")), "uploaded statement must be deleted"


def test_statement_upload_requires_an_active_subscription(server, api, ws_url, org_id, stub_engine):
    _, _, company_id = setup_company(server, api, ws_url, org_id)
    db_exec(
        "UPDATE organization_subscriptions SET status='pending', expires_at=NULL WHERE organization_id=:org_id",
        org_id=uid(org_id),
    )

    response = upload(api, company_id)

    assert response.status_code == 402
    assert "active subscription" in response.json()["detail"].lower()
    assert api.get(f"/companies/{company_id}/bank-imports").json() == []


def test_statement_upload_is_allowed_during_trial(server, api, ws_url, org_id, stub_engine):
    _, _, company_id = setup_company(server, api, ws_url, org_id)
    db_exec(
        "UPDATE organization_subscriptions SET status='trial', expires_at=:expires_at WHERE organization_id=:org_id",
        expires_at=(datetime.now(timezone.utc) + timedelta(days=2)).isoformat(),
        org_id=uid(org_id),
    )

    response = upload(api, company_id)

    assert response.status_code == 202
    assert wait_ready(api, company_id, response.json()["id"])["status"] == "READY"


def test_csv_statement_import_works_without_the_optional_engine(server, api, ws_url, org_id, monkeypatch):
    _, _, cid = setup_company(server, api, ws_url, org_id)
    monkeypatch.setattr(engine, "is_available", lambda: False)
    monkeypatch.setattr(engine, "process_statement", lambda *args, **kwargs: pytest.fail("CSV must use the tabular parser"))
    content = (
        "Transaction Date,Description,Ref No,Debit,Credit,Balance,Account No\n"
        "2026-04-01,UPI PAYMENT,TXN-1,200.00,,800.00,123456789012\n"
        "2026-04-02,CLIENT PAYMENT,TXN-2,,500.00,1300.00,123456789012\n"
    ).encode()

    response = upload(api, cid, content=content, name="statement.csv")
    assert response.status_code == 202, response.text
    detail = wait_ready(api, cid, response.json()["id"])
    assert detail["opening_balance"] == "1000.00"
    assert detail["closing_balance"] == "1300.00"
    assert [row["debit"] for row in detail["transactions"]] == ["200.00", "0.00"]
    assert [row["credit"] for row in detail["transactions"]] == ["0.00", "500.00"]
    assert [row["cheque_reference"] for row in detail["transactions"]] == ["TXN-1", "TXN-2"]
    assert detail["bank_account_number"] == "123456789012"
    assert detail["balance_check"]["ok"] is True
    assert not list(Path(os.environ["TALLYENTRY_BANK_IMPORT_DIR"]).glob("*"))


def test_custom_bank_template_maps_user_defined_columns(server, api, ws_url, org_id, monkeypatch):
    _, token, company_id = setup_company(server, api, ws_url, org_id)
    monkeypatch.setattr(engine, "is_available", lambda: False)
    monkeypatch.setattr(engine, "process_statement", lambda *args, **kwargs: pytest.fail("Custom CSV must use the tabular parser"))
    template = api.post(
        f"/companies/{company_id}/import-templates",
        json={
            "name": "Unusual bank export",
            "kind": "bank_statement",
            "file_format": "spreadsheet",
            "mapping": {
                "date": "Posting Day",
                "narration": "Transaction Info",
                "debit": "Money Out",
                "credit": "Money In",
                "balance": "Available Funds",
                "reference": "Trace Code",
            },
        },
    )
    assert template.status_code == 201, template.text
    content = (
        "Posting Day,Transaction Info,Money Out,Money In,Available Funds,Trace Code\n"
        "2026-04-01,UPI PAYMENT,200.00,,800.00,TX-9\n"
        "2026-04-02,CLIENT PAYMENT,,500.00,1300.00,TX-10\n"
    ).encode()

    response = upload(api, company_id, content=content, name="custom.csv", template_id=template.json()["id"])
    assert response.status_code == 202, response.text
    detail = wait_ready(api, company_id, response.json()["id"])
    assert [row["debit"] for row in detail["transactions"]] == ["200.00", "0.00"]
    assert [row["credit"] for row in detail["transactions"]] == ["0.00", "500.00"]
    assert [row["cheque_reference"] for row in detail["transactions"]] == ["TX-9", "TX-10"]
    base = f"/companies/{company_id}/bank-imports/{detail['id']}"
    api.patch(base, json={"bank_ledger_name": "HDFC Bank"})
    approve_all(api, company_id, detail)
    posted, _ = run(post_and_collect(server, api, ws_url, token, company_id, detail["id"]))
    assert posted.status_code == 202 and posted.json()["queued"] == 2, posted.text
    done = api.get(base)
    assert done.status_code == 200 and done.json()["counts"]["posted"] == 2
    uses = db_exec(
        "SELECT successful_uses FROM import_templates WHERE id=:id",
        id=uid(template.json()["id"]),
    )
    assert uses[0][0] == 1


def test_xlsx_statement_import_works_without_the_optional_engine(server, api, ws_url, org_id, monkeypatch):
    from io import BytesIO
    from openpyxl import Workbook

    _, _, cid = setup_company(server, api, ws_url, org_id)
    monkeypatch.setattr(engine, "is_available", lambda: False)
    monkeypatch.setattr(engine, "process_statement", lambda *args, **kwargs: pytest.fail("Excel must use the tabular parser"))
    workbook = Workbook()
    sheet = workbook.active
    sheet.append(["Date", "Particulars", "Amount", "Type", "Running Balance"])
    sheet.append(["01/04/2026", "Cash withdrawal", 250, "Dr", 750])
    content = BytesIO()
    workbook.save(content)

    response = upload(api, cid, content=content.getvalue(), name="statement.xlsx")
    assert response.status_code == 202, response.text
    detail = wait_ready(api, cid, response.json()["id"])
    assert detail["opening_balance"] == "1000.00"
    assert detail["transactions"][0]["date"] == "2026-04-01"
    assert detail["transactions"][0]["debit"] == "250.00"
    assert detail["transactions"][0]["credit"] == "0.00"
    assert detail["balance_check"]["ok"] is True


@pytest.mark.parametrize("filename", [
    "bank-statement-withdrawals-deposits.xlsx",
    "bank-statement-amount-dr-cr.xlsx",
])
def test_vouchrit_bank_statement_templates_are_supported(server, api, ws_url, org_id, monkeypatch, filename):
    from io import BytesIO
    from openpyxl import load_workbook

    _, _, cid = setup_company(server, api, ws_url, org_id)
    monkeypatch.setattr(engine, "is_available", lambda: False)
    sample = Path(__file__).resolve().parents[3] / "apps" / "web" / "public" / "templates" / "bank-statements" / filename
    workbook = load_workbook(BytesIO(sample.read_bytes()))
    sheet = workbook.worksheets[0]
    headers = [str(sheet.cell(9, column).value or "") for column in range(1, 6)]
    if "Withdrawals" in headers:
        values = [date(2026, 4, 1), "Cash withdrawal", 200, None, 800]
    else:
        values = [date(2026, 4, 1), "Cash withdrawal", 200, "Debit", 800]
    for column, value in enumerate(values, start=1):
        sheet.cell(10, column, value)
    content = BytesIO()
    workbook.save(content)

    response = upload(api, cid, content=content.getvalue(), name=filename)
    assert response.status_code == 202, response.text
    detail = wait_ready(api, cid, response.json()["id"])
    assert detail["opening_balance"] == "1000.00"
    assert detail["transactions"][0]["date"] == "2026-04-01"
    assert detail["transactions"][0]["debit"] == "200.00"
    assert detail["transactions"][0]["credit"] == "0.00"
    assert detail["balance_check"]["ok"] is True


def voucher_export_csv(voucher_type="Receipt"):
    return (
        "Date,Voucher Type,Voucher No,Ledger,Debit,Credit,Narration\n"
        f"2026-04-01,{voucher_type},SBI-0001,SBI Bank,1000.00,,\n"
        f"2026-04-01,{voucher_type},SBI-0001,Suspense,,1000.00,\n"
        "2026-04-02,Payment,SBI-0002,Suspense,250.00,,\n"
        "2026-04-02,Payment,SBI-0002,SBI Bank,,250.00,\n"
    ).encode()


def test_voucher_export_groups_ledger_lines_and_detects_bank_ledger(server, api, ws_url, org_id, monkeypatch):
    _, _, cid = setup_company(server, api, ws_url, org_id)
    monkeypatch.setattr(engine, "is_available", lambda: False)
    response = upload(api, cid, content=voucher_export_csv(), name="vouchers.csv")
    assert response.status_code == 202, response.text
    detail = wait_ready(api, cid, response.json()["id"])
    assert detail["counts"]["total"] == 2
    assert detail["bank_ledger_name"] == "SBI Bank"
    assert [row["voucher_type"] for row in detail["transactions"]] == ["Receipt", "Payment"]
    assert [row["ledger_name"] for row in detail["transactions"]] == ["Suspense", "Suspense"]
    assert [(row["debit"], row["credit"]) for row in detail["transactions"]] == [
        ("0.00", "1000.00"), ("250.00", "0.00")
    ]


async def post_voucher_export(server, api, ws_url, token, cid, import_id, available_types):
    got = []
    async with FakeBridge(ws_url, token) as b, httpx.AsyncClient(base_url=server + "/api/v1", headers=api.headers, timeout=20) as c:
        task = asyncio.create_task(
            c.post(
                f"/companies/{cid}/bank-imports/{import_id}/post",
                json={"acknowledge_balance_issues": True},
            )
        )
        ledgers = await b.recv()
        assert ledgers["type"] == "query" and ledgers["query"] == "ledgers"
        await b.send({
            "type": "query.result",
            "correlation_id": ledgers["correlation_id"],
            "query": "ledgers",
            "ok": True,
            "ledgers": [{"name": "SBI Bank", "parent": "Bank Accounts"}, {"name": "Suspense", "parent": "Suspense A/c"}],
        })
        types = await b.recv()
        assert types["type"] == "query" and types["query"] == "masters" and types["kind"] == "voucher_type"
        await b.send({
            "type": "query.result",
            "correlation_id": types["correlation_id"],
            "query": "masters",
            "ok": True,
            "kind": "voucher_type",
            "rows": [{"name": name, "isactive": "Yes"} for name in available_types],
        })
        response = await task
        if response.status_code != 202:
            return response, got
        for _ in range(response.json()["queued"]):
            cmd = await b.recv()
            got.append(cmd)
            await b.event(cmd, "job.accepted", "accepted")
            await b.event(cmd, "job.completed", "success")
        await asyncio.sleep(0.5)
        return response, got


def test_voucher_export_posts_its_available_tally_types(server, api, ws_url, org_id, monkeypatch):
    connector_id, token, cid = setup_company(server, api, ws_url, org_id)
    monkeypatch.setattr(engine, "is_available", lambda: False)
    response = upload(api, cid, content=voucher_export_csv(), name="vouchers.csv")
    detail = wait_ready(api, cid, response.json()["id"])
    base = f"/companies/{cid}/bank-imports/{detail['id']}"
    approved = api.post(
        f"{base}/transactions/bulk",
        json={"transaction_ids": [row["id"] for row in detail["transactions"]], "review_status": "APPROVED"},
    )
    assert approved.status_code == 200, approved.text
    result, commands = run(post_voucher_export(server, api, ws_url, token, cid, detail["id"], ["Payment", "Receipt"]))
    assert result.status_code == 202, result.text
    vouchers = [command["job"]["voucher"] for command in commands]
    assert [voucher["voucher_type"] for voucher in vouchers] == ["Receipt", "Payment"]
    assert vouchers[0]["lines"] == [
        {"ledger": "Suspense", "amount": "1000.00", "is_debit": False, "is_party": False, "bill_ref": None},
        {"ledger": "SBI Bank", "amount": "1000.00", "is_debit": True, "is_party": False, "bill_ref": None},
    ]


def test_voucher_export_refuses_types_not_available_in_tally(server, api, ws_url, org_id, monkeypatch):
    _, token, cid = setup_company(server, api, ws_url, org_id)
    monkeypatch.setattr(engine, "is_available", lambda: False)
    response = upload(api, cid, content=voucher_export_csv(), name="vouchers.csv")
    detail = wait_ready(api, cid, response.json()["id"])
    api.post(
        f"/companies/{cid}/bank-imports/{detail['id']}/transactions/bulk",
        json={"transaction_ids": [row["id"] for row in detail["transactions"]], "review_status": "APPROVED"},
    )
    result, commands = run(post_voucher_export(server, api, ws_url, token, cid, detail["id"], ["Receipt"]))
    assert result.status_code == 422
    assert any(problem["code"] == "VOUCHER_TYPE_UNKNOWN" for problem in result.json()["problems"])
    assert not commands


def test_suggests_ledger_from_similar_previously_approved_narration(server, api, ws_url, org_id):
    _, _, cid = setup_company(server, api, ws_url, org_id)
    previous = ready_import(api, cid)
    prior_row = previous["transactions"][0]
    saved = api.patch(
        f"/companies/{cid}/bank-imports/{previous['id']}/transactions/{prior_row['id']}",
        json={"ledger_name": "Office Rent", "review_status": "APPROVED"},
    )
    assert saved.status_code == 200, saved.text

    current_response = upload(api, cid, content=pdf("similar-transaction"), name="next.pdf")
    assert current_response.status_code == 202, current_response.text
    current = wait_ready(api, cid, current_response.json()["id"])
    suggested = current["transactions"][0]
    assert suggested["suggested_ledger_name"] == "Office Rent"
    assert suggested["suggestion_match_count"] == 1
    assert suggested["review_status"] == "PENDING"  # a suggestion never approves a row


def test_auto_assign_ledgers_batches_safe_rows_and_preserves_review_safeguards(server, api, ws_url, org_id):
    _, _, cid = setup_company(server, api, ws_url, org_id)
    detail = ready_import(api, cid)
    base = f"/companies/{cid}/bank-imports/{detail['id']}"
    pending, approved, skipped = detail["transactions"]

    assert api.patch(base, json={"bank_ledger_name": "HDFC Bank"}).status_code == 200
    assert api.patch(
        f"{base}/transactions/{approved['id']}",
        json={"review_status": "APPROVED"},
    ).status_code == 200
    assert api.patch(
        f"{base}/transactions/{skipped['id']}",
        json={"review_status": "SKIPPED"},
    ).status_code == 200

    response = api.post(
        f"{base}/transactions/auto-assign-ledgers",
        json={
            "assignments": [
                {"transaction_id": pending["id"], "ledger_name": "Office Rent"},
                {"transaction_id": approved["id"], "ledger_name": "Sales"},
                {"transaction_id": skipped["id"], "ledger_name": "HDFC Bank"},
            ]
        },
    )

    assert response.status_code == 204, response.text
    assert response.content == b""
    updated = api.get(base).json()["transactions"]
    assert updated[0]["ledger_name"] == "Office Rent"
    assert updated[0]["review_status"] == "PENDING"
    assert updated[1]["ledger_name"] == "Sales"
    assert updated[1]["review_status"] == "PENDING"  # changed approved content must be re-reviewed
    assert updated[2]["ledger_name"] == "Suspense"
    assert updated[2]["review_status"] == "SKIPPED"


def test_keyword_rule_assigns_matching_rows_and_applies_to_future_uploads(server, api, ws_url, org_id):
    _, _, cid = setup_company(server, api, ws_url, org_id)
    first = ready_import(api, cid)
    previous_import = ready_import(api, cid, content=pdf("keyword-rule-existing"))
    previous_row = previous_import["transactions"][0]
    approved = api.patch(
        f"/companies/{cid}/bank-imports/{previous_import['id']}/transactions/{previous_row['id']}",
        json={"review_status": "APPROVED"},
    )
    assert approved.status_code == 200, approved.text

    response = api.post(
        f"/companies/{cid}/bank-imports/{first['id']}/ledger-rules",
        json={"keyword": "ABC TRADERS", "ledger_name": "Office Rent"},
    )
    assert response.status_code == 200, response.text
    assigned = response.json()["transactions"]
    assert assigned[0]["ledger_name"] == "Office Rent"
    assert assigned[0]["matched_rule_keyword"] == "ABC TRADERS"
    assert assigned[0]["review_status"] == "PENDING"
    assert assigned[1]["ledger_name"] == assigned[2]["ledger_name"] == "Suspense"

    updated_previous = api.get(f"/companies/{cid}/bank-imports/{previous_import['id']}")
    assert updated_previous.status_code == 200, updated_previous.text
    updated_row = updated_previous.json()["transactions"][0]
    assert updated_row["ledger_name"] == "Office Rent"
    assert updated_row["review_status"] == "PENDING"

    rules = api.get(f"/companies/{cid}/bank-imports/ledger-rules")
    assert rules.status_code == 200
    assert rules.json() == [{"id": rules.json()[0]["id"], "keyword": "ABC TRADERS", "ledger_name": "Office Rent"}]

    next_import = ready_import(api, cid, content=pdf("keyword-rule-future"))
    assert next_import["transactions"][0]["ledger_name"] == "Office Rent"
    assert next_import["transactions"][0]["matched_rule_keyword"] == "ABC TRADERS"
    assert next_import["transactions"][0]["review_status"] == "PENDING"


def test_suspense_cannot_be_saved_as_a_narration_rule_target(server, api, ws_url, org_id):
    _, _, cid = setup_company(server, api, ws_url, org_id)
    detail = ready_import(api, cid)
    response = api.post(
        f"/companies/{cid}/bank-imports/{detail['id']}/ledger-rules",
        json={"keyword": "INB MK", "ledger_name": "Suspense"},
    )
    assert response.status_code == 422
    assert "Suspense is only a fallback" in response.json()["detail"]


def test_bank_ledger_cannot_be_a_narration_rule_or_counter_ledger(server, api, ws_url, org_id):
    _, _, cid = setup_company(server, api, ws_url, org_id)
    detail = ready_import(api, cid)
    base = f"/companies/{cid}/bank-imports/{detail['id']}"
    saved_bank = api.patch(base, json={"bank_ledger_name": "HDFC Bank"})
    assert saved_bank.status_code == 200, saved_bank.text

    rule = api.post(
        f"{base}/ledger-rules",
        json={"keyword": "ABC TRADERS", "ledger_name": "hdfc bank"},
    )
    assert rule.status_code == 422
    assert "cannot be assigned as a counter-ledger" in rule.json()["detail"]

    row_id = detail["transactions"][0]["id"]
    assigned = api.patch(
        f"{base}/transactions/{row_id}",
        json={"ledger_name": "hdfc bank"},
    )
    assert assigned.status_code == 422
    assert assigned.json()["problems"][0]["code"] == "COUNTER_LEDGER_IS_BANK"


def test_existing_bank_counter_ledger_row_gets_second_best_history_suggestion(server, api, ws_url, org_id, stub_engine):
    _, _, cid = setup_company(server, api, ws_url, org_id)
    previous = ready_import(api, cid)
    prior_row = previous["transactions"][0]
    saved = api.patch(
        f"/companies/{cid}/bank-imports/{previous['id']}/transactions/{prior_row['id']}",
        json={"ledger_name": "Office Rent", "review_status": "APPROVED"},
    )
    assert saved.status_code == 200, saved.text

    stub_engine["result"]["bank_ledger_name"] = "HDFC Bank"
    stub_engine["result"]["transactions"][0]["ledger_name"] = "HDFC Bank"
    current_response = upload(api, cid, content=pdf("bank-ledger-as-counter"), name="bad-ledger.pdf")
    assert current_response.status_code == 202, current_response.text
    current = wait_ready(api, cid, current_response.json()["id"])
    row = current["transactions"][0]
    assert row["ledger_name"] == "HDFC Bank"
    assert row["suggested_ledger_name"] == "Office Rent"
    assert "The counter-ledger cannot be the bank ledger itself." in row["issues"]


def test_conflicting_keyword_rules_leave_matching_rows_for_manual_review(server, api, ws_url, org_id):
    _, _, cid = setup_company(server, api, ws_url, org_id)
    detail = ready_import(api, cid)
    base = f"/companies/{cid}/bank-imports/{detail['id']}/ledger-rules"
    first = api.post(base, json={"keyword": "ABC", "ledger_name": "Office Rent"})
    assert first.status_code == 200, first.text
    second = api.post(base, json={"keyword": "TRADERS", "ledger_name": "Sales"})
    assert second.status_code == 200, second.text
    assert second.json()["transactions"][0]["rule_conflict"] is True
    assert second.json()["transactions"][0]["ledger_name"] == "Office Rent"

    next_import = ready_import(api, cid, content=pdf("conflicting-rule-future"))
    assert next_import["transactions"][0]["ledger_name"] == "Suspense"
    assert next_import["transactions"][0]["rule_conflict"] is True


def test_create_bank_ledger_uses_reviewed_account_number(server, api, ws_url, org_id, stub_engine):
    _, token, cid = setup_company(server, api, ws_url, org_id)
    stub_engine["result"]["bank_account_number"] = "123456789012"
    detail = ready_import(api, cid)

    async def create():
        async with FakeBridge(ws_url, token) as bridge, httpx.AsyncClient(
            base_url=server + "/api/v1", headers=api.headers, timeout=15
        ) as client:
            request = asyncio.create_task(
                client.post(f"/companies/{cid}/bank-imports/{detail['id']}/create-bank-ledger")
            )
            query = await bridge.recv()
            assert query["type"] == "query" and query["query"] == "ledgers"
            await bridge.send({
                "type": "query.result",
                "correlation_id": query["correlation_id"],
                "query": "ledgers",
                "ok": True,
                "ledgers": [{"name": name, "parent": parent} for name, parent in LEDGERS],
            })
            command = await bridge.recv()
            ledger = command["job"]["ledger"]
            assert command["job"]["operation"] == "create_ledger"
            assert ledger["name"] == "HDFC Bank - A/c ending 9012"
            assert ledger["parent"] == "Bank Accounts"
            assert ledger["bank_account_number"] == "123456789012"
            await bridge.event(command, "job.accepted", "accepted")
            await bridge.event(command, "job.completed", "success")
            response = await request
            assert response.status_code == 200, response.text
            assert response.json()["status"] == "SUCCEEDED"
            assert response.json()["ledger_name"] == ledger["name"]
            saved = client.get(f"/companies/{cid}/bank-imports/{detail['id']}")
            return await saved

    saved = run(create())
    assert saved.status_code == 200
    assert saved.json()["bank_ledger_name"] == "HDFC Bank - A/c ending 9012"


def test_rejects_bad_uploads(server, api, ws_url, org_id):
    _, _, cid = setup_company(server, api, ws_url, org_id)
    assert upload(api, cid, name="evil.exe").status_code == 415
    assert upload(api, cid, content=b"not a pdf at all").status_code == 415  # extension says pdf, bytes disagree
    assert upload(api, cid, content=b"").status_code == 422
    assert upload(api, cid, bank_key="NOPE").status_code == 422
    r = upload(api, cid, name="../../etc/passwd.pdf")  # client file names are never used as paths
    assert r.status_code == 202 and r.json()["source_filename"] == "passwd.pdf"


def test_same_file_twice_is_refused_but_a_failed_attempt_can_be_retried(server, api, ws_url, org_id, stub_engine):
    _, _, cid = setup_company(server, api, ws_url, org_id)
    content = pdf()
    first = upload(api, cid, content=content).json()
    wait_ready(api, cid, first["id"])
    dup = upload(api, cid, content=content)
    assert dup.status_code == 409 and first["id"] in dup.json()["detail"]

    stub_engine["result"] = ValueError("Could not identify the bank")
    bad = upload(api, cid).json()
    assert wait_ready(api, cid, bad["id"], "FAILED")["error"] == "Could not identify the bank"


def test_engine_crash_never_leaks_statement_text(server, api, ws_url, org_id, stub_engine):
    _, _, cid = setup_company(server, api, ws_url, org_id)
    stub_engine["result"] = RuntimeError("row 4: SALARY 55,000 ACCOUNT 123456789")
    d = wait_ready(api, cid, upload(api, cid).json()["id"], "FAILED")
    assert "123456789" not in d["error"] and "SALARY" not in d["error"]


def test_missing_ocr_component_is_reported_as_a_server_setup_problem(server, api, ws_url, org_id, stub_engine):
    _, _, cid = setup_company(server, api, ws_url, org_id)
    stub_engine["result"] = ModuleNotFoundError("No module named 'easyocr'")
    d = wait_ready(api, cid, upload(api, cid).json()["id"], "FAILED")
    assert "OCR" in d["error"] and "easyocr" not in d["error"]


def test_other_organizations_cannot_see_an_import(server, api, ws_url, org_id):
    _, _, cid = setup_company(server, api, ws_url, org_id)
    d = ready_import(api, cid)
    with httpx.Client(base_url=server + "/api/v1", timeout=15) as other:
        other.post("/auth/register", json={"full_name": "Eve", "organization_name": "Evil Org", "email": f"e{uuid.uuid4().hex[:8]}@example.com", "contact_phone": "9876543210", "password": "Valid-Passw0rd"})
        other.headers["Authorization"] = "Bearer " + other.cookies.get("tallyentry_token")
        assert other.get(f"/companies/{cid}/bank-imports/{d['id']}").status_code == 404
        assert other.get(f"/companies/{cid}/bank-imports").status_code == 404


def test_balance_chain_catches_a_misread_amount(server, api, ws_url, org_id, stub_engine):
    _, _, cid = setup_company(server, api, ws_url, org_id)
    bad = statement()
    bad["transactions"][1]["credit"] = "500.00"  # OCR read 5000 as 500
    stub_engine["result"] = bad
    d = ready_import(api, cid)
    assert d["balance_check"]["ok"] is False
    assert d["balance_check"]["mismatches"][0]["seq"] == 2


# --------------------------------------------------------------- review rules

def test_review_rules(server, api, ws_url, org_id, stub_engine):
    _, _, cid = setup_company(server, api, ws_url, org_id)
    broken = statement()
    broken["transactions"][0]["date"] = "garbage"
    stub_engine["result"] = broken
    d = ready_import(api, cid)
    t1 = d["transactions"][0]
    assert t1["date"] is None and t1["issues"], "unreadable date must block"
    base = f"/companies/{cid}/bank-imports/{d['id']}"
    r = api.patch(f"{base}/transactions/{t1['id']}", json={"review_status": "APPROVED"})
    assert r.status_code == 422 and r.json()["problems"][0]["code"] == "NOT_APPROVABLE"
    ok = api.patch(f"{base}/transactions/{t1['id']}", json={"date": "2026-04-01", "ledger_name": "Office Rent", "review_status": "APPROVED"})
    assert ok.status_code == 200 and ok.json()["transactions"][0]["review_status"] == "APPROVED"
    # Changing what would be posted withdraws the approval.
    edited = api.patch(f"{base}/transactions/{t1['id']}", json={"narration": "changed"}).json()
    assert edited["transactions"][0]["review_status"] == "PENDING"
    # The bank ledger cannot also be the counter-ledger.
    api.patch(base, json={"bank_ledger_name": "HDFC Bank"})
    same = api.patch(f"{base}/transactions/{t1['id']}", json={"ledger_name": "hdfc bank", "review_status": "APPROVED"})
    assert same.status_code == 422


# --------------------------------------------------------------- posting

async def serve_ledgers(b, ledgers=LEDGERS):
    cmd = await b.recv()
    assert cmd["type"] == "query" and cmd["query"] == "ledgers"
    await b.send({"type": "query.result", "correlation_id": cmd["correlation_id"], "query": "ledgers", "ok": True,
                  "ledgers": [{"name": n, "parent": p} for n, p in ledgers]})


async def post_and_collect(server, api, ws_url, token, cid, imp_id, body=None, replies="success", ledgers=LEDGERS):
    """POST /post with a fake Bridge attached; returns (http response, [job commands received])."""
    got = []
    async with FakeBridge(ws_url, token) as b, httpx.AsyncClient(base_url=server + "/api/v1", headers=api.headers, timeout=20) as c:
        t = asyncio.create_task(c.post(f"/companies/{cid}/bank-imports/{imp_id}/post", json=body or {}))
        recv = asyncio.create_task(b.recv(8))
        await asyncio.wait({t, recv}, return_when=asyncio.FIRST_COMPLETED)
        if t.done() and not recv.done():  # refused by the cheap checks before any ledger query was needed
            recv.cancel()
            return await t, got
        first = await recv
        if first.get("type") == "query":
            await b.send({"type": "query.result", "correlation_id": first["correlation_id"], "query": "ledgers", "ok": True,
                          "ledgers": [{"name": n, "parent": p} for n, p in ledgers]})
            r = await t
            if r.status_code != 202:
                return r, got
            n = r.json()["queued"]
            for i in range(n):
                cmd = await asyncio.wait_for(b.recv(), 8)
                got.append(cmd)
                if replies == "success":
                    await b.event(cmd, "job.accepted", "accepted"); await b.event(cmd, "job.completed", "success")
                elif replies == "silent":
                    break  # never answer: the first voucher times out and the batch must halt
            if replies == "silent":
                await asyncio.sleep(4)  # timeout (2s) + halt
            else:
                await asyncio.sleep(0.5)
            return r, got
        return await t, got


def test_posting_builds_correct_vouchers_in_statement_order(server, api, ws_url, org_id):
    cid_conn, token, cid = setup_company(server, api, ws_url, org_id)
    d = ready_import(api, cid)
    base = f"/companies/{cid}/bank-imports/{d['id']}"
    api.patch(base, json={"bank_ledger_name": "hdfc bank"})  # wrong case on purpose: Tally's spelling must be used
    approve_all(api, cid, d, ledger="office rent")
    r, cmds = run(post_and_collect(server, api, ws_url, token, cid, d["id"]))
    assert r.status_code == 202 and r.json()["queued"] == 3
    vs = [c["job"] for c in cmds]
    assert [j["operation"] for j in vs] == ["create_voucher"] * 3
    pay, rec, atm = (j["voucher"] for j in vs)
    assert pay["voucher_type"] == "Payment" and pay["date"] == "2026-04-01" and pay["auto_number"] is True
    assert pay["lines"] == [{"ledger": "Office Rent", "amount": "200.00", "is_debit": True, "is_party": False, "bill_ref": None},
                            {"ledger": "HDFC Bank", "amount": "200.00", "is_debit": False, "is_party": False, "bill_ref": None}]
    assert rec["voucher_type"] == "Receipt" and [l["is_debit"] for l in rec["lines"]] == [False, True]  # Cr counter, Dr bank
    assert atm["voucher_type"] == "Payment" and atm["lines"][0]["amount"] == "300.00"
    refs = [j["voucher"]["reference"] for j in vs]
    assert len(set(refs)) == 3 and refs[0].endswith("-00001") and refs[2].endswith("-00003")
    assert all(j["id"] == j["idempotency_key"] and j["company_name"] == "Demo Co" for j in vs)
    done = api.get(base).json()
    assert done["counts"]["posted"] == 3 and all(t["posting"]["status"] == "SUCCEEDED" for t in done["transactions"])
    # Posted rows are frozen, cannot be re-posted, and the import cannot be deleted (audit trail).
    t0 = done["transactions"][0]["id"]
    assert api.patch(f"{base}/transactions/{t0}", json={"narration": "x"}).status_code == 422
    assert api.delete(base).status_code == 409
    again, _ = run(post_and_collect(server, api, ws_url, token, cid, d["id"]))
    assert again.status_code == 409


def test_receipt_debits_the_bank(server, api, ws_url, org_id):
    _, token, cid = setup_company(server, api, ws_url, org_id)
    d = ready_import(api, cid)
    api.patch(f"/companies/{cid}/bank-imports/{d['id']}", json={"bank_ledger_name": "HDFC Bank"})
    approve_all(api, cid, d, ledger="Sales")
    _, cmds = run(post_and_collect(server, api, ws_url, token, cid, d["id"]))
    receipt = cmds[1]["job"]["voucher"]
    assert receipt["voucher_type"] == "Receipt"
    assert receipt["lines"][0] == {"ledger": "Sales", "amount": "5000.00", "is_debit": False, "is_party": False, "bill_ref": None}
    assert receipt["lines"][1] == {"ledger": "HDFC Bank", "amount": "5000.00", "is_debit": True, "is_party": False, "bill_ref": None}


def test_only_approved_rows_are_posted(server, api, ws_url, org_id):
    _, token, cid = setup_company(server, api, ws_url, org_id)
    d = ready_import(api, cid)
    base = f"/companies/{cid}/bank-imports/{d['id']}"
    api.patch(base, json={"bank_ledger_name": "HDFC Bank"})
    api.post(f"{base}/transactions/bulk", json={"transaction_ids": [d["transactions"][0]["id"]], "ledger_name": "Office Rent", "review_status": "APPROVED"})
    api.post(f"{base}/transactions/bulk", json={"transaction_ids": [d["transactions"][1]["id"]], "review_status": "SKIPPED"})
    r, cmds = run(post_and_collect(server, api, ws_url, token, cid, d["id"]))
    assert r.json()["queued"] == 1 and len(cmds) == 1
    c = api.get(base).json()["counts"]
    assert c["posted"] == 1 and c["pending"] == 1 and c["skipped"] == 1


def test_posting_preconditions(server, api, ws_url, org_id, stub_engine):
    _, token, cid = setup_company(server, api, ws_url, org_id)
    d = ready_import(api, cid)
    base = f"/companies/{cid}/bank-imports/{d['id']}"
    # no bank ledger chosen
    r, _ = run(post_and_collect(server, api, ws_url, token, cid, d["id"]))
    assert r.status_code == 422 and "bank ledger" in r.json()["detail"]
    api.patch(base, json={"bank_ledger_name": "HDFC Bank"})
    # nothing approved
    r, _ = run(post_and_collect(server, api, ws_url, token, cid, d["id"]))
    assert r.status_code == 409
    # ledger missing in Tally -> refused before anything is queued
    approve_all(api, cid, d, ledger="Office Rent")
    r, _ = run(post_and_collect(server, api, ws_url, token, cid, d["id"], ledgers=[("HDFC Bank", "Bank Accounts")]))
    assert r.status_code == 422 and r.json()["problems"][0]["code"] == "LEDGER_UNKNOWN"
    assert api.get("/jobs").json() == [], "a refused post must not leave jobs behind"
    # unknown bank ledger
    r, _ = run(post_and_collect(server, api, ws_url, token, cid, d["id"], ledgers=[("Office Rent", "x")]))
    assert any(p["code"] == "BANK_LEDGER_UNKNOWN" for p in r.json()["problems"])


def test_balance_mismatch_blocks_posting_unless_acknowledged(server, api, ws_url, org_id, stub_engine):
    _, token, cid = setup_company(server, api, ws_url, org_id)
    bad = statement(); bad["transactions"][1]["credit"] = "500.00"
    stub_engine["result"] = bad
    d = ready_import(api, cid)
    api.patch(f"/companies/{cid}/bank-imports/{d['id']}", json={"bank_ledger_name": "HDFC Bank"})
    approve_all(api, cid, d)
    r, _ = run(post_and_collect(server, api, ws_url, token, cid, d["id"]))
    assert r.status_code == 422 and any(p["code"] == "BALANCE_MISMATCH" for p in r.json()["problems"])
    r, cmds = run(post_and_collect(server, api, ws_url, token, cid, d["id"], body={"acknowledge_balance_issues": True}))
    assert r.status_code == 202 and len(cmds) == 3


def test_overlapping_statement_duplicates_are_skipped_while_other_rows_post(server, api, ws_url, org_id, stub_engine):
    _, token, cid = setup_company(server, api, ws_url, org_id)
    first = ready_import(api, cid)
    api.patch(f"/companies/{cid}/bank-imports/{first['id']}", json={"bank_ledger_name": "HDFC Bank"})
    approve_all(api, cid, first)
    run(post_and_collect(server, api, ws_url, token, cid, first["id"]))

    overlap = statement()
    overlap["transactions"].append({
        "date": "2026-04-04",
        "narration": "UNIQUE ELECTRIC BILL",
        "debit": "100.00",
        "credit": "0.00",
        "running_balance": "5400.00",
        "ledger_name": "Suspense",
        "cheque_reference": None,
        "confidence_status": "needs_review",
        "validation_messages": [],
    })
    overlap["closing_balance"] = "5400.00"
    stub_engine["result"] = overlap
    second = ready_import(api, cid)
    api.patch(f"/companies/{cid}/bank-imports/{second['id']}", json={"bank_ledger_name": "HDFC Bank"})
    approve_all(api, cid, second)
    r, cmds = run(post_and_collect(server, api, ws_url, token, cid, second["id"]))
    assert r.status_code == 202, r.text
    assert r.json()["queued"] == 1 and r.json()["skipped_duplicates"] == 3
    assert len(cmds) == 1
    assert cmds[0]["job"]["voucher"]["date"] == "2026-04-04"
    after = api.get(f"/companies/{cid}/bank-imports/{second['id']}").json()
    assert [t["review_status"] for t in after["transactions"][:3]] == ["SKIPPED"] * 3
    assert after["transactions"][3]["review_status"] == "APPROVED"


def test_identical_rows_inside_one_statement_are_not_mistaken_for_duplicates(server, api, ws_url, org_id, stub_engine):
    _, token, cid = setup_company(server, api, ws_url, org_id)
    twin = statement(closing_balance="5300.00")
    row = dict(twin["transactions"][0]); row["running_balance"] = "600.00"
    twin["transactions"] = [twin["transactions"][0], row]  # two identical 200.00 coffees on the same day
    twin["closing_balance"] = "600.00"
    stub_engine["result"] = twin
    d = ready_import(api, cid)
    api.patch(f"/companies/{cid}/bank-imports/{d['id']}", json={"bank_ledger_name": "HDFC Bank"})
    approve_all(api, cid, d)
    r, cmds = run(post_and_collect(server, api, ws_url, token, cid, d["id"]))
    assert r.status_code == 202 and len(cmds) == 2


def test_an_uncertain_voucher_halts_the_batch_and_nothing_else_is_sent(server, api, ws_url, org_id):
    _, token, cid = setup_company(server, api, ws_url, org_id)
    d = ready_import(api, cid)
    base = f"/companies/{cid}/bank-imports/{d['id']}"
    api.patch(base, json={"bank_ledger_name": "HDFC Bank"})
    approve_all(api, cid, d)
    r, cmds = run(post_and_collect(server, api, ws_url, token, cid, d["id"], replies="silent"))
    assert len(cmds) == 1, "only the first voucher may have been sent"
    done = api.get(base).json()
    states = [t["posting"]["status"] for t in done["transactions"]]
    assert states == ["UNCERTAIN", "FAILED", "FAILED"]
    assert "halted" in done["transactions"][1]["posting"]["error"]
    assert api.delete(base).status_code == 409  # the uncertain one must be kept

    # A re-post is refused while the outcome is unknown for any row it would touch? Only FAILED rows are eligible,
    # and the UNCERTAIN row is never re-sent: the Bridge settles it, then the user posts the rest.
    r2, cmds2 = run(post_and_collect(server, api, ws_url, token, cid, d["id"]))
    assert r2.status_code == 202 and r2.json()["queued"] == 2 and len(cmds2) == 2
