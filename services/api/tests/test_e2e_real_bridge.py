"""End to end: the real API server <-> the REAL Bridge (C#, WebSocket transport, job processor) <-> a mock Tally.

Skipped unless .NET 8 and a built Bridge E2E host are available:
    cd <bridge repo> && dotnet build tools/TallyEntry.Bridge.E2EHost
    TALLYENTRY_BRIDGE_DIR=<bridge repo> pytest tests/test_e2e_real_bridge.py
"""

import json
import os
import shutil
import subprocess
import tempfile
import threading
import time
import uuid
from pathlib import Path

import httpx
import pytest

from app.domains.bank_imports import engine
from tests.conftest import db_exec

BRIDGE_DIR = Path(os.environ.get("TALLYENTRY_BRIDGE_DIR", "/home/claude/tallyentry-bridge/tallyentry-bridge"))
HOST_DLL = BRIDGE_DIR / "tools/TallyEntry.Bridge.E2EHost/bin/Debug/net8.0/TallyEntry.Bridge.E2EHost.dll"
pytestmark = pytest.mark.skipif(not (shutil.which("dotnet") and HOST_DLL.exists()), reason="needs dotnet and a built Bridge E2E host")

GUID, NAME = "11111111-2222-3333-4444-555555555555", "Demo Co"
ROWS = [("2026-04-01", "UPI/ABC TRADERS", "200.00", "0.00", "800.00"),
        ("2026-04-02", "NEFT SALARY CLIENT", "0.00", "5000.00", "5800.00"),
        ("2026-04-03", "ATM WDL", "300.00", "0.00", "5500.00")]


def statement(rows=ROWS, opening="1000.00", closing="5500.00"):
    return {"detected_bank": "HDFC", "bank_label": "HDFC Bank", "opening_balance": opening, "closing_balance": closing, "warnings": [],
            "transactions": [{"date": d, "narration": n, "debit": db, "credit": cr, "running_balance": rb, "ledger_name": "Suspense",
                              "cheque_reference": None, "confidence_status": "needs_review", "validation_messages": []} for d, n, db, cr, rb in rows]}


class Env:
    pass


@pytest.fixture(scope="module")
def env(server):
    from app.domains.auth.ratelimit import register_limiter
    register_limiter.hits.clear()
    e = Env()
    e.api = httpx.Client(base_url=server + "/api/v1", timeout=30)
    email = f"e2e{uuid.uuid4().hex[:8]}@example.com"
    assert e.api.post("/auth/register", json={"full_name": "E2E", "organization_name": "E2E Org", "email": email, "contact_phone": "9876543210", "password": "Valid-Passw0rd"}).status_code == 201
    from datetime import datetime, timezone
    db_exec("update users set email_verified_at = :now where email = :e", now=datetime.now(timezone.utc).replace(tzinfo=None), e=email)
    e.api.headers["Authorization"] = "Bearer " + e.api.cookies.get("tallyentry_token"); e.api.cookies.clear()

    created = e.api.post("/connectors", json={"name": "E2E PC"}).json()
    data_dir = tempfile.mkdtemp(prefix="bridge-e2e-")
    proc = subprocess.Popen(["dotnet", str(HOST_DLL), "--api", server, "--code", created["pairing_code"], "--data", data_dir, "--guid", GUID, "--name", NAME],
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    log, ready = [], threading.Event()

    def pump():
        for line in proc.stdout:
            log.append(line)
            if line.startswith("E2E_READY"):
                e.state_url = f"http://127.0.0.1:{line.split('state_port=')[1].split()[0]}"
                ready.set()
    threading.Thread(target=pump, daemon=True).start()
    assert ready.wait(60), "Bridge host did not start:\n" + "".join(log)
    e.log, e.connector_id, e.proc = log, created["id"], proc

    for _ in range(100):  # wait for pairing + WebSocket connection
        row = [c for c in e.api.get("/connectors").json() if c["id"] == created["id"]][0]
        if row["online"]:
            break
        time.sleep(0.2)
    else:
        raise AssertionError("Bridge never came online:\n" + "".join(log))
    e.paired = row["paired"]
    yield e
    proc.terminate()
    try:
        proc.wait(10)
    except subprocess.TimeoutExpired:
        proc.kill()
    shutil.rmtree(data_dir, ignore_errors=True)


def tally(env) -> dict:
    return httpx.get(env.state_url + "/state", timeout=5).json()


def wait_for(fn, timeout=30, what="condition"):
    end = time.time() + timeout
    while time.time() < end:
        r = fn()
        if r:
            return r
        time.sleep(0.25)
    raise AssertionError(f"timed out waiting for {what}")


@pytest.fixture(scope="module")
def stub(env):
    mp = pytest.MonkeyPatch()
    state = {"result": statement()}
    mp.setattr(engine, "is_available", lambda: True)
    mp.setattr(engine, "supported_banks", lambda: [{"key": "HDFC", "label": "HDFC Bank", "default_ledger": "Suspense"}])
    mp.setattr(engine, "process_statement", lambda path, bank_key, pdf_password: state["result"])
    yield state
    mp.undo()


def test_bridge_paired_with_code_and_connected(env):
    assert env.paired is True
    cred = env.api.get("/connectors").json()[0]
    assert cred["online"] is True


def test_discovery_reads_real_tally_through_the_real_bridge(env):
    r = env.api.post(f"/connectors/{env.connector_id}/companies/discover")
    assert r.status_code == 200, r.text + "".join(env.log[-15:])
    c = r.json()[0]
    assert c["tally_guid"] == GUID and c["name"] == NAME and c["tally_version"] == "TallyPrime 6.0"
    env.company_id = c["id"]


def test_ledger_list_get_and_create_hit_tally(env):
    cid = env.api.get("/companies").json()[0]["id"]
    listed = env.api.get(f"/companies/{cid}/ledgers").json()["ledgers"]
    assert {"HDFC Bank", "Office Rent", "Sales", "Suspense"} <= {l["name"] for l in listed}
    assert env.api.get(f"/companies/{cid}/ledgers/Office%20Rent").json()["parent_group"] == "Indirect Expenses"
    assert env.api.get(f"/companies/{cid}/ledgers/No%20Such").status_code == 404

    r = env.api.post(f"/companies/{cid}/ledgers", json={"name": "ABC Traders", "parent_group": "Sundry Debtors"})
    assert r.status_code == 200 and r.json()["status"] == "SUCCEEDED", r.text
    assert tally(env)["ledgers"]["ABC Traders"] == "Sundry Debtors"
    update = env.api.patch(
        f"/companies/{cid}/ledgers/ABC%20Traders",
        json={"name": "ABC Traders Updated", "opening_balance": "250.75"},
    )
    assert update.status_code == 200 and update.json()["status"] == "SUCCEEDED", update.text
    assert tally(env)["ledgers"]["ABC Traders Updated"] == "Sundry Debtors"
    delete = env.api.delete(f"/companies/{cid}/ledgers/ABC%20Traders%20Updated")
    assert delete.status_code == 200 and delete.json()["status"] == "SUCCEEDED", delete.text
    assert "ABC Traders Updated" not in tally(env)["ledgers"]


def _import_ready(env, rows=None):
    cid = env.api.get("/companies").json()[0]["id"]
    r = env.api.post(f"/companies/{cid}/bank-imports", files={"file": ("s.pdf", b"%PDF-1.4 " + uuid.uuid4().hex.encode(), "application/pdf")})
    assert r.status_code == 202, r.text
    imp = r.json()["id"]
    d = wait_for(lambda: (lambda x: x if x["status"] == "READY" else None)(env.api.get(f"/companies/{cid}/bank-imports/{imp}").json()), what="extraction")
    base = f"/companies/{cid}/bank-imports/{imp}"
    env.api.patch(base, json={"bank_ledger_name": "HDFC Bank"})
    ids = [t["id"] for t in d["transactions"]]
    ok = env.api.post(f"{base}/transactions/bulk", json={"transaction_ids": ids, "ledger_name": "Office Rent", "review_status": "APPROVED"})
    assert ok.status_code == 200, ok.text
    return base


def test_bank_statement_becomes_vouchers_in_tally(env, stub):
    base = _import_ready(env)
    r = env.api.post(f"{base}/post", json={})
    assert r.status_code == 202, r.text
    d = wait_for(lambda: (lambda x: x if x["counts"].get("posted") == 3 else None)(env.api.get(base).json()), what="3 posted vouchers")
    assert all(t["posting"]["status"] == "SUCCEEDED" for t in d["transactions"])
    vs = tally(env)["vouchers"]
    assert len(vs) == 3
    by_ref = {v["Reference"]: v for v in vs}
    assert len(by_ref) == 3 and sorted(v["Type"] for v in vs) == ["Payment", "Payment", "Receipt"]
    assert sorted(v["Total"] for v in vs) == [200, 300, 5000]


def test_lost_reply_after_tally_applied_is_posted_exactly_once(env, stub):
    """Tally APPLIES the voucher, then the connection drops before the reply. The Bridge must reconcile by reference and report
    success; the API must end SUCCEEDED, and Tally must hold exactly ONE voucher for the row (never zero, never two)."""
    stub["result"] = statement(rows=[("2026-05-01", "UPI/LOST REPLY", "750.00", "0.00", "250.00")], opening="1000.00", closing="250.00")
    before = len(tally(env)["vouchers"])
    base = _import_ready(env)
    httpx.get(env.state_url + "/fault/DropAfterProcessing")
    assert env.api.post(f"{base}/post", json={}).status_code == 202
    d = wait_for(lambda: (lambda x: x if x["transactions"][0]["posting"]["status"] in ("SUCCEEDED", "FAILED") else None)(env.api.get(base).json()),
                 timeout=60, what="reconciled outcome")
    assert d["transactions"][0]["posting"]["status"] == "SUCCEEDED", d["transactions"][0]["posting"]
    assert len(tally(env)["vouchers"]) == before + 1, "exactly one voucher must exist for the row"
    job = env.api.get(f"/jobs/{d['transactions'][0]['posting']['job_id']}").json()
    assert job["result_payload"]["reconciled"] is True


def test_an_invalid_job_is_rejected_by_the_bridge_without_touching_tally(env, stub):
    """A voucher for a ledger that Tally does not have: the API's pre-flight stops it, so nothing reaches Tally."""
    stub["result"] = statement(rows=[("2026-06-01", "X", "10.00", "0.00", "990.00")], opening="1000.00", closing="990.00")
    cid = env.api.get("/companies").json()[0]["id"]
    before = tally(env)["import_requests"]
    r = env.api.post(f"/companies/{cid}/bank-imports", files={"file": ("t.pdf", b"%PDF-1.4 " + uuid.uuid4().hex.encode(), "application/pdf")}).json()
    base = f"/companies/{cid}/bank-imports/{r['id']}"
    d = wait_for(lambda: (lambda x: x if x["status"] == "READY" else None)(env.api.get(base).json()), what="extraction")
    env.api.patch(base, json={"bank_ledger_name": "HDFC Bank"})
    env.api.post(f"{base}/transactions/bulk", json={"transaction_ids": [d["transactions"][0]["id"]], "ledger_name": "Made Up Ledger", "review_status": "APPROVED"})
    resp = env.api.post(f"{base}/post", json={})
    assert resp.status_code == 422 and resp.json()["problems"][0]["code"] == "LEDGER_UNKNOWN"
    assert tally(env)["import_requests"] == before


# ---------------------------------------------------------------- new read endpoints, through the REAL Bridge

def _cid(env):
    return env.api.get("/companies").json()[0]["id"]


def test_masters_are_read_through_the_real_bridge(env):
    cid = _cid(env)
    groups = env.api.get(f"/companies/{cid}/groups")
    assert groups.status_code == 200, groups.text + "".join(env.log[-10:])
    by = {g["name"]: g for g in groups.json()["items"]}
    assert by["Sundry Debtors"]["parent"] == "Current Assets" and by["Sundry Debtors"]["nature"] == "asset"
    for path in ("stock-items", "stock-groups", "units", "godowns", "cost-centres", "cost-categories", "voucher-types"):
        r = env.api.get(f"/companies/{cid}/{path}")
        assert r.status_code == 200 and r.json()["total"] == 0, (path, r.text)       # the mock company has none of these seeded
    assert env.api.get(f"/companies/{cid}/groups/No%20Such%20Group").status_code == 404


def test_a_voucher_posted_by_the_api_is_read_back_through_the_real_bridge(env):
    cid = _cid(env)
    today = time.strftime("%Y-%m-%d")
    body = {"date": today, "narration": "E2E rent", "reference": "E2E-READ-1",
            "lines": [{"ledger": "Office Rent", "amount": "250.00", "is_debit": True}, {"ledger": "HDFC Bank", "amount": "250.00", "is_debit": False}]}
    posted = env.api.post(f"/companies/{cid}/journals", json=body)
    assert posted.status_code == 200 and posted.json()["status"] == "SUCCEEDED", posted.text + "".join(env.log[-10:])

    listed = env.api.get(f"/companies/{cid}/vouchers", params={"from": today, "to": today, "include_entries": "true"})
    assert listed.status_code == 200, listed.text
    mine = [v for v in listed.json()["items"] if v["reference"] == "E2E-READ-1"]
    assert len(mine) == 1
    v = mine[0]
    assert v["voucher_type"] == "Journal" and v["date"] == today and v["amount"] == "250.00" and v["is_cancelled"] is False
    assert sorted((e["ledger"], e["amount"], e["side"]) for e in v["entries"]) == [("HDFC Bank", "250.00", "Cr"), ("Office Rent", "250.00", "Dr")]

    one = env.api.get(f"/companies/{cid}/vouchers/{v['guid']}")
    assert one.status_code == 200 and one.json()["guid"] == v["guid"] and len(one.json()["entries"]) == 2
    assert env.api.get(f"/companies/{cid}/vouchers/00000000-no-such-voucher").status_code == 404
    assert [x["reference"] for x in env.api.get(f"/companies/{cid}/journals", params={"from": today, "to": today}).json()["items"]].count("E2E-READ-1") == 1
    assert env.api.get(f"/companies/{cid}/sales", params={"from": today, "to": today}).json()["total"] == 0           # type filter works on the real wire

    st = env.api.get(f"/companies/{cid}/reports/ledger", params={"ledger": "Office Rent", "from": today, "to": today}).json()
    line = next(item for item in st["items"] if item["number"] == v["number"])
    assert line["voucher_type"] == "Payment" and line["amount"] == "250.00"
    day = env.api.get(f"/companies/{cid}/reports/daybook", params={"date": today}).json()
    assert any(x["reference"] == "E2E-READ-1" for x in day["items"]) and any(t["voucher_type"] == "Journal" for t in day["totals_by_type"])
    tb = env.api.get(f"/companies/{cid}/reports/trial-balance", params={"hide_zero": "false"})
    assert tb.status_code == 200 and {"HDFC Bank", "Office Rent"} <= {l["name"] for g in tb.json()["groups"] for l in g["ledgers"]}


def test_xml_document_import_posts_into_tally_exactly_once(env, tmp_path):
    cid = _cid(env)
    xml = (b'<ENVELOPE><BODY><DATA><TALLYMESSAGE><VOUCHER VCHTYPE="Journal" ACTION="Create"><DATE>20261105</DATE><VOUCHERNUMBER>XML-E2E-1</VOUCHERNUMBER>'
           b"<NARRATION>from xml</NARRATION><ALLLEDGERENTRIES.LIST><LEDGERNAME>office rent</LEDGERNAME><AMOUNT>-75.50</AMOUNT></ALLLEDGERENTRIES.LIST>"
           b"<ALLLEDGERENTRIES.LIST><LEDGERNAME>hdfc bank</LEDGERNAME><AMOUNT>75.50</AMOUNT></ALLLEDGERENTRIES.LIST></VOUCHER></TALLYMESSAGE></DATA></BODY></ENVELOPE>")
    from app.core.config import get_settings
    get_settings().documents_dir = str(tmp_path / "docs")
    up = env.api.post(f"/companies/{cid}/documents", files={"file": ("e2e.xml", xml)})
    assert up.status_code == 201, up.text
    did = up.json()["id"]
    before = len([v for v in tally(env)["vouchers"]])
    prev = env.api.get(f"/companies/{cid}/documents/{did}/import/preview", params={"check_tally": "true"})
    assert prev.status_code == 200 and prev.json()["valid_count"] == 1, prev.text          # ledgers/types validated against (mock) Tally
    first = env.api.post(f"/companies/{cid}/documents/{did}/import/post", json={})
    assert first.status_code == 200 and first.json()["succeeded"] == 1, first.text + "".join(env.log[-10:])
    landed = [v for v in tally(env)["vouchers"]]
    assert len(landed) == before + 1 and any("XML-E2E-1" in json.dumps(v) for v in landed)
    assert env.api.post(f"/companies/{cid}/documents/{did}/import/post", json={}).status_code == 409
    assert len(tally(env)["vouchers"]) == before + 1                                           # never twice

    exp = env.api.post(f"/companies/{cid}/exports", json={"report": "daybook", "from_date": "2026-11-01", "to_date": "2026-11-30"})
    assert exp.status_code == 201, exp.text
    csv = env.api.get(f"/companies/{cid}/documents/{exp.json()['id']}/download").content.decode("utf-8-sig")
    assert "XML-E2E-1" in csv and "75.50" in csv
