"""API <-> Bridge integration: pairing, the wire format, job lifecycle and reconciliation of UNCERTAIN jobs."""

import asyncio
import time
import uuid
from datetime import datetime, timedelta, timezone

import httpx
import pytest

from tests.conftest import db_exec, uid
from tests.fake_bridge import FakeBridge, pair, register_company


def run(coro):
    return asyncio.run(coro)


def new_connector(api):
    r = api.post("/connectors", json={"name": "Office PC"})
    assert r.status_code == 201, r.text
    return r.json()


def paired_connector(server, api):
    c = new_connector(api)
    p = run(pair(server, c["pairing_code"]))
    assert p.status_code == 200, p.text
    return c["id"], p.json()["device_token"]


# ------------------------------------------------------------------ pairing

def test_create_returns_pairing_code_and_keeps_the_legacy_token(api):
    c = new_connector(api)
    assert c["device_token"] and c["paired"] is False  # the web UI still gets its token
    assert len(c["pairing_code"]) == 14 and c["pairing_code"].count("-") == 2


def test_pairing_is_single_use_and_issues_a_working_token(server, api, ws_url):
    c = new_connector(api)
    ok = run(pair(server, c["pairing_code"], "dev-A"))
    assert ok.status_code == 200 and ok.json()["connector_id"] == c["id"]
    again = run(pair(server, c["pairing_code"], "dev-B"))
    assert again.status_code == 401  # a used code is dead
    assert run(pair(server, "AAAA-BBBB-CCCC")).status_code == 401  # unknown code: same answer, no oracle

    async def go():
        async with FakeBridge(ws_url, ok.json()["device_token"]):
            await asyncio.sleep(0.3)
            return api.get("/connectors").json()[0]
    row = run(go())
    assert row["online"] is True and row["paired"] is True


def test_bridge_activation_starts_the_organization_trial(server, api, db_exec_function):
    org_id = api.get("/auth/me").json()["organization"]["id"]
    db_exec_function(
        "update organization_subscriptions set status = 'trial_pending' where organization_id = :org",
        org=uid(org_id),
    )
    connector = new_connector(api)
    fingerprint = uuid.uuid4().hex.ljust(64, "0")

    paired = run(pair(server, connector["pairing_code"], machine_fingerprints=[fingerprint]))
    assert paired.status_code == 200, paired.text
    assert "machine_fingerprints" not in paired.json()
    billing = api.get("/billing").json()
    assert billing["status"] == "trial"
    assert fingerprint not in str(billing)
    started_at = datetime.fromisoformat(billing["starts_at"])
    expires_at = datetime.fromisoformat(billing["expires_at"])
    assert expires_at - started_at == timedelta(days=5)


def test_pairing_without_device_fingerprint_does_not_start_a_trial(server, api, db_exec_function):
    org_id = api.get("/auth/me").json()["organization"]["id"]
    db_exec_function(
        "update organization_subscriptions set status = 'trial_pending' where organization_id = :org",
        org=uid(org_id),
    )
    connector = new_connector(api)

    paired = run(pair(server, connector["pairing_code"], machine_fingerprints=[]))
    assert paired.status_code == 200, paired.text
    assert api.get("/billing").json()["status"] == "trial_pending"


def test_existing_paired_bridge_registers_its_trial_device_after_upgrade(server, api, db_exec_function, ws_url):
    org_id = api.get("/auth/me").json()["organization"]["id"]
    db_exec_function(
        "update organization_subscriptions set status = 'trial', starts_at = :started, expires_at = :expires where organization_id = :org",
        started=datetime.now(timezone.utc).replace(tzinfo=None),
        expires=(datetime.now(timezone.utc) + timedelta(days=2)).replace(tzinfo=None),
        org=uid(org_id),
    )
    existing_connector = new_connector(api)
    paired = run(pair(server, existing_connector["pairing_code"], machine_fingerprints=[]))
    assert paired.status_code == 200
    fingerprint = uuid.uuid4().hex.ljust(64, "0")

    async def report_existing_device():
        async with FakeBridge(ws_url, paired.json()["device_token"], [fingerprint]):
            await asyncio.sleep(0.1)

    run(report_existing_device())
    assert api.get("/connectors").json()[0]["device_info"].get("machine_fingerprints") is None

    email = f"upgraded-device-{uuid.uuid4().hex[:8]}@example.com"
    with httpx.Client(base_url=str(api.base_url), timeout=15) as second_account:
        signup = second_account.post(
            "/auth/register",
            json={
                "full_name": "Repeat Trial User",
                "organization_name": "Repeat Trial Organization",
                "email": email,
                "contact_phone": "9876543210",
                "password": "Valid-Passw0rd",
            },
        )
        assert signup.status_code == 201
        db_exec_function(
            "update users set email_verified_at = :now where email = :email",
            now=datetime.now(timezone.utc).replace(tzinfo=None),
            email=email,
        )
        connector = second_account.post("/connectors", json={"name": "Reused PC"})
        assert connector.status_code == 201
        response = run(pair(
            server,
            connector.json()["pairing_code"],
            machine_fingerprints=[fingerprint],
        ))
        assert response.status_code == 200
        assert second_account.get("/billing").json()["status"] == "pending"


def test_invalid_fingerprint_is_not_returned_in_pairing_error(server):
    fingerprint = "not-a-valid-device-fingerprint"
    response = httpx.post(
        server + "/api/v1/connectors/pair",
        json={
            "code": "AAAA-BBBB-CCCC",
            "device_id": "test-device",
            "machine_fingerprints": [fingerprint],
        },
        timeout=15,
    )
    assert response.status_code == 422
    assert fingerprint not in response.text


def test_same_bridge_device_cannot_start_a_second_organization_trial(server, api, db_exec_function):
    org_id = api.get("/auth/me").json()["organization"]["id"]
    db_exec_function(
        "update organization_subscriptions set status = 'trial_pending' where organization_id = :org",
        org=uid(org_id),
    )
    fingerprint = uuid.uuid4().hex.ljust(64, "0")
    first_connector = new_connector(api)
    first_pairing = run(pair(server, first_connector["pairing_code"], machine_fingerprints=[fingerprint]))
    assert first_pairing.status_code == 200, first_pairing.text
    assert api.get("/billing").json()["status"] == "trial"

    email = f"same-device-{uuid.uuid4().hex[:8]}@example.com"
    with httpx.Client(base_url=str(api.base_url), timeout=15) as second_account:
        signup = second_account.post(
            "/auth/register",
            json={
                "full_name": "Second Trial User",
                "organization_name": "Second Trial Organization",
                "email": email,
                "contact_phone": "9876543210",
                "password": "Valid-Passw0rd",
            },
        )
        assert signup.status_code == 201, signup.text
        db_exec_function(
            "update users set email_verified_at = :now where email = :email",
            now=datetime.now(timezone.utc).replace(tzinfo=None),
            email=email,
        )
        second_connector = second_account.post("/connectors", json={"name": "Same PC"})
        assert second_connector.status_code == 201, second_connector.text
        pairing = run(pair(
            server,
            second_connector.json()["pairing_code"],
            machine_fingerprints=[fingerprint],
        ))
        assert pairing.status_code == 200, pairing.text
        assert second_account.get("/billing").json()["status"] == "pending"


def test_pairing_code_is_case_and_dash_insensitive(server, api):
    c = new_connector(api)
    typed = c["pairing_code"].lower().replace("-", " ")
    assert run(pair(server, typed)).status_code == 200


def test_expired_pairing_code_is_refused(server, api):
    c = new_connector(api)
    from datetime import datetime
    db_exec("update connectors set pairing_expires_at = :t where id = :i", t=datetime(2000, 1, 1), i=uid(c["id"]))
    assert run(pair(server, c["pairing_code"])).status_code == 401


def test_revoked_connector_cannot_pair_or_connect(server, api, ws_url):
    c = new_connector(api)
    api.post(f"/connectors/{c['id']}/revoke")
    assert run(pair(server, c["pairing_code"])).status_code == 401
    cid, token = paired_connector(server, api)
    api.post(f"/connectors/{cid}/revoke")

    async def go():
        with pytest.raises(Exception):
            async with FakeBridge(ws_url, token) as b:
                await b.recv(2)
    run(go())


def test_connector_must_be_revoked_before_delete_and_can_then_be_deleted(api):
    connector = new_connector(api)

    active_delete = api.delete(f"/connectors/{connector['id']}")
    assert active_delete.status_code == 400
    assert api.get(f"/connectors/{connector['id']}").status_code == 200

    revoked = api.post(f"/connectors/{connector['id']}/revoke")
    assert revoked.status_code == 200
    deleted = api.delete(f"/connectors/{connector['id']}")
    assert deleted.status_code == 204
    assert api.get(f"/connectors/{connector['id']}").status_code == 404


def test_ledger_update_and_delete_are_sent_as_bridge_jobs(server, api, ws_url, org_id):
    cid, token, company_id = setup_company(server, api, ws_url, org_id)

    async def go():
        async with FakeBridge(ws_url, token) as b, httpx.AsyncClient(base_url=server + "/api/v1", headers=api.headers, timeout=15) as c:
            update_task = asyncio.create_task(c.patch(
                f"/companies/{company_id}/ledgers/ABC%20Traders",
                json={"name": "Acme", "parent_group": "Sundry Creditors", "opening_balance": "125.50"},
            ))
            update_cmd = await b.recv()
            assert update_cmd["job"]["operation"] == "update_ledger"
            assert update_cmd["job"]["ledger_update"] == {
                "target_name": "ABC Traders", "name": "Acme", "parent": "Sundry Creditors", "opening_balance": "125.50",
            }
            await b.event(update_cmd, "job.accepted", "accepted")
            await b.event(update_cmd, "job.completed", "success")
            assert (await update_task).json()["status"] == "SUCCEEDED"

            delete_task = asyncio.create_task(c.delete(f"/companies/{company_id}/ledgers/Acme"))
            delete_cmd = await b.recv()
            assert delete_cmd["job"]["operation"] == "delete_ledger"
            assert delete_cmd["job"]["ledger_name"] == "Acme"
            await b.event(delete_cmd, "job.accepted", "accepted")
            await b.event(delete_cmd, "job.completed", "success")
            assert (await delete_task).json()["status"] == "SUCCEEDED"
    run(go())


def test_repairing_replaces_the_token(server, api, ws_url):
    cid, old = paired_connector(server, api)
    code = api.post(f"/connectors/{cid}/pairing-code").json()["pairing_code"]
    new = run(pair(server, code, "dev-2")).json()["device_token"]
    assert new != old

    async def go():
        with pytest.raises(Exception):
            async with FakeBridge(ws_url, old) as b:  # the old token no longer authenticates
                await b.recv(2)
        async with FakeBridge(ws_url, new):
            await asyncio.sleep(0.2)
    run(go())


def test_pairing_attempts_are_rate_limited(server):
    codes = [run(pair(server, f"ZZZZ-ZZZZ-{i:04d}".replace("0", "A"))).status_code for i in range(14)]
    assert 429 in codes


def test_websocket_without_valid_token_is_refused(ws_url):
    async def go():
        with pytest.raises(Exception):
            async with FakeBridge(ws_url, "not-a-token") as b:
                await b.recv(2)
    run(go())


# ------------------------------------------------------------------ discovery + reads

def setup_company(server, api, ws_url, org_id):
    cid, token = paired_connector(server, api)
    headers = dict(api.headers)
    company_id = run(register_company(server, headers, token, ws_url, cid))
    return cid, token, company_id


def test_discovery_uses_the_bridge_wire_format(server, api, ws_url, org_id):
    cid, token, company_id = setup_company(server, api, ws_url, org_id)
    companies = api.get("/companies").json()
    assert companies[0]["tally_guid"] == "guid-demo" and companies[0]["tally_version"] == "TallyPrime 6.0"


def test_company_label_is_editable_without_renaming_tally_company(server, api, ws_url, org_id):
    _, _, company_id = setup_company(server, api, ws_url, org_id)
    updated = api.patch(f"/companies/{company_id}", json={"display_name": "Books FY26"})
    assert updated.status_code == 200, updated.text
    assert updated.json()["display_name"] == "Books FY26"
    assert updated.json()["name"] == "Demo Co"
    assert api.patch(f"/companies/{company_id}", json={"display_name": "   "}).json()["display_name"] is None
    gst = api.patch(f"/companies/{company_id}", json={
        "gstin": "03abcde1234f1z5",
        "gst_state": "Punjab",
        "gst_registration_type": "Regular",
    })
    assert gst.status_code == 200, gst.text
    assert gst.json()["gstin"] == "03ABCDE1234F1Z5"
    assert gst.json()["gst_state"] == "Punjab"
    assert gst.json()["gst_registration_type"] == "Regular"
    assert api.patch(f"/companies/{company_id}", json={"gst_state": "Haryana"}).status_code == 422
    assert api.patch(f"/companies/{company_id}", json={"gstin": "not-a-gstin"}).status_code == 422
    assert api.get(f"/companies/{company_id}").json()["gstin"] == "03ABCDE1234F1Z5"


def test_admin_can_reassign_company_from_a_revoked_connector(server, api, ws_url, org_id):
    revoked_id, _, company_id = setup_company(server, api, ws_url, org_id)
    assert api.post(f"/connectors/{revoked_id}/revoke").status_code == 200
    assert api.get(f"/companies/{company_id}/bank-imports").status_code == 409

    replacement = new_connector(api)
    assigned = api.patch(
        f"/companies/{company_id}/connector",
        json={"connector_id": replacement["id"]},
    )
    assert assigned.status_code == 200, assigned.text
    assert assigned.json()["connector_id"] == replacement["id"]
    assert api.get(f"/companies/{company_id}/bank-imports").status_code == 200

    rejected = api.patch(
        f"/companies/{company_id}/connector",
        json={"connector_id": revoked_id},
    )
    assert rejected.status_code == 409
    missing = api.patch(
        f"/companies/{company_id}/connector",
        json={"connector_id": str(uuid.uuid4())},
    )
    assert missing.status_code == 404


def test_company_is_auto_assigned_when_only_one_active_connector_remains(server, api, ws_url, org_id):
    revoked_id, _, company_id = setup_company(server, api, ws_url, org_id)
    assert api.post(f"/connectors/{revoked_id}/revoke").status_code == 200
    replacement = new_connector(api)

    imports = api.get(f"/companies/{company_id}/bank-imports")
    assert imports.status_code == 200, imports.text
    company = next(item for item in api.get("/companies").json() if item["id"] == company_id)
    assert company["connector_id"] == replacement["id"]


def test_connector_logs_record_registration_and_rename(server, api):
    connector = new_connector(api)
    assert api.patch(f"/connectors/{connector['id']}", json={"name": "Renamed PC"}).status_code == 200
    logs = api.get(f"/connectors/{connector['id']}/logs").json()
    assert [entry["event"] for entry in logs][:2] == ["renamed", "registered"]


def test_jobs_filter_by_date_paginate_and_cancel_only_queued(server, api, ws_url, org_id):
    connector_id, _, company_id = setup_company(server, api, ws_url, org_id)
    job_id = str(uuid.uuid4())
    now = datetime.now(timezone.utc).replace(tzinfo=None).isoformat(sep=" ")
    db_exec(
        """insert into sync_jobs
        (id, organization_id, company_id, connector_id, created_by, action, correlation_id, status,
         request_payload, created_at, updated_at)
        values (:id, :org, :company, :connector, 'test-user', 'ledger.create', 'corr-test', 'QUEUED',
         '{}', :created, :updated)""",
        id=uid(job_id), org=uid(str(org_id)), company=uid(company_id), connector=uid(connector_id), created=now, updated=now,
    )
    listed = api.get("/jobs", params={"status": "QUEUED", "action": "ledger", "from": now[:10], "to": now[:10], "limit": 1, "offset": 0})
    assert listed.status_code == 200 and [job["id"] for job in listed.json()] == [job_id]
    assert api.post(f"/jobs/{job_id}/cancel").status_code == 204
    assert api.get("/jobs", params={"status": "QUEUED"}).json() == []


def test_company_list_excludes_closed_companies_while_connector_is_online(server, api, ws_url, org_id):
    cid, token = paired_connector(server, api)

    async def go():
        async with FakeBridge(ws_url, token) as b, httpx.AsyncClient(base_url=server + "/api/v1", headers=api.headers, timeout=15) as c:
            discover = asyncio.create_task(c.post(f"/connectors/{cid}/companies/discover"))
            old_query = await b.recv()
            await b.reply_companies(old_query, [("guid-old", "Old Company")])
            assert (await discover).status_code == 200

            await b.send({
                "type": "heartbeat",
                "connector_id": cid,
                "agent_version": "1.0.0",
                "status": "online",
                "tally_instances": [],
                "active_companies": [{"name": "Current Company", "company_guid": "guid-current"}],
                "metrics": {},
            })
            await asyncio.sleep(0.2)

            discover = asyncio.create_task(c.post(f"/connectors/{cid}/companies/discover"))
            current_query = await b.recv()
            await b.reply_companies(current_query, [("guid-current", "Current Company")])
            assert (await discover).status_code == 200
            companies = (await c.get("/companies")).json()
            assert [company["tally_guid"] for company in companies] == ["guid-current"]
    run(go())


def test_ledger_list_and_get_and_not_found(server, api, ws_url, org_id):
    cid, token, company_id = setup_company(server, api, ws_url, org_id)

    async def go():
        async with FakeBridge(ws_url, token) as b, httpx.AsyncClient(base_url=server + "/api/v1", headers=api.headers, timeout=15) as c:
            t = asyncio.create_task(c.get(f"/companies/{company_id}/ledgers"))
            cmd = await b.recv()
            assert cmd["query"] == "ledgers" and cmd["company_guid"] == "guid-demo"
            await b.send({"type": "query.result", "correlation_id": cmd["correlation_id"], "query": "ledgers", "ok": True,
                          "ledgers": [{"name": "ABC Traders", "parent": "Sundry Debtors", "opening_balance": "25.50"}]})
            listed = (await t).json()
            assert listed == {"ledgers": [{"name": "ABC Traders", "parent_group": "Sundry Debtors", "opening_balance": "25.50", "tally_id": None}]}

            t = asyncio.create_task(c.get(f"/companies/{company_id}/ledger-groups"))
            cmd = await b.recv()
            assert cmd["query"] == "ledger_groups" and cmd["company_guid"] == "guid-demo"
            await b.send({"type": "query.result", "correlation_id": cmd["correlation_id"], "query": "ledger_groups", "ok": True,
                          "groups": ["Sundry Debtors", "Bank Accounts"]})
            assert (await t).json() == {"groups": ["Sundry Debtors", "Bank Accounts"]}

            t = asyncio.create_task(c.get(f"/companies/{company_id}/ledgers/ABC%20Traders"))
            cmd = await b.recv()
            assert cmd["query"] == "ledger" and cmd["name"] == "ABC Traders"
            await b.send({"type": "query.result", "correlation_id": cmd["correlation_id"], "query": "ledger", "ok": True,
                          "ledger": {"name": "ABC Traders", "parent": "Sundry Debtors"}})
            assert (await t).json()["parent_group"] == "Sundry Debtors"

            t = asyncio.create_task(c.get(f"/companies/{company_id}/ledgers/Nope"))
            cmd = await b.recv()
            await b.send({"type": "query.result", "correlation_id": cmd["correlation_id"], "query": "ledger", "ok": False,
                          "error_code": "NOT_FOUND", "error_message": "Ledger 'Nope' not found"})
            assert (await t).status_code == 404
    run(go())


# ------------------------------------------------------------------ writes

LEDGER = {"name": "XYZ Suppliers", "parent_group": "Sundry Creditors"}


def test_ledger_create_roundtrip_and_idempotency_key_is_the_job_id(server, api, ws_url, org_id):
    cid, token, company_id = setup_company(server, api, ws_url, org_id)

    async def go():
        async with FakeBridge(ws_url, token) as b, httpx.AsyncClient(base_url=server + "/api/v1", headers=api.headers, timeout=15) as c:
            t = asyncio.create_task(c.post(f"/companies/{company_id}/ledgers", json=LEDGER))
            cmd = await b.recv()
            job = cmd["job"]
            assert cmd["type"] == "job" and job["operation"] == "create_ledger"
            assert job["ledger"] == {"name": "XYZ Suppliers", "parent": "Sundry Creditors", "opening_balance": "0"}
            assert job["company_guid"] == "guid-demo" and job["company_name"] == "Demo Co"
            assert job["id"] == job["idempotency_key"]
            await b.event(cmd, "job.accepted", "accepted")
            await b.event(cmd, "job.completed", "success")
            r = await t
            assert r.status_code == 200 and r.json()["status"] == "SUCCEEDED"
            assert r.json()["job_id"] == job["id"]
    run(go())


def test_connector_reported_failure_is_failed_with_message(server, api, ws_url, org_id):
    cid, token, company_id = setup_company(server, api, ws_url, org_id)

    async def go():
        async with FakeBridge(ws_url, token) as b, httpx.AsyncClient(base_url=server + "/api/v1", headers=api.headers, timeout=15) as c:
            t = asyncio.create_task(c.post(f"/companies/{company_id}/ledgers", json=LEDGER))
            cmd = await b.recv()
            await b.event(cmd, "job.failed", "failed", error_code="TALLY_VALIDATION_ERROR", error_message="Ledger already exists")
            r = await t
            assert r.status_code == 422 and r.json()["status"] == "FAILED"
            assert "already exists" in r.json()["error"]
    run(go())


def test_timeout_is_uncertain_and_a_later_bridge_event_resolves_it(server, api, ws_url, org_id):
    """The core reconciliation path: no reply -> UNCERTAIN (never FAILED); Bridge later proves the outcome."""
    cid, token, company_id = setup_company(server, api, ws_url, org_id)

    async def go():
        async with FakeBridge(ws_url, token) as b, httpx.AsyncClient(base_url=server + "/api/v1", headers=api.headers, timeout=15) as c:
            t = asyncio.create_task(c.post(f"/companies/{company_id}/ledgers", json=LEDGER))
            cmd = await b.recv()  # swallow it: no reply
            r = await t  # command timeout is 2s in tests
            assert r.status_code == 202 and r.json()["status"] == "UNCERTAIN"
            job_id = r.json()["job_id"]

            # Bridge reconciles against Tally and reports the proven outcome, long after the request ended.
            await b.event(cmd["job"]["id"], "job.completed", "success", correlation=False, reconciled=True, voucher_id=None)
            await asyncio.sleep(0.3)
            j = (await c.get(f"/jobs/{job_id}")).json()
            assert j["status"] == "SUCCEEDED" and j["result_payload"]["reconciled"] is True

            # Duplicate delivery (at-least-once) and a contradictory late event are both ignored: final states stick.
            await b.event(cmd["job"]["id"], "job.completed", "success", correlation=False, reconciled=True)
            await b.event(cmd["job"]["id"], "job.failed", "failed", correlation=False, error_code="X", error_message="late")
            await asyncio.sleep(0.3)
            assert (await c.get(f"/jobs/{job_id}")).json()["status"] == "SUCCEEDED"
    run(go())


def test_bridge_uncertain_event_releases_the_request_immediately(server, api, ws_url, org_id):
    cid, token, company_id = setup_company(server, api, ws_url, org_id)

    async def go():
        async with FakeBridge(ws_url, token) as b, httpx.AsyncClient(base_url=server + "/api/v1", headers=api.headers, timeout=15) as c:
            t = asyncio.create_task(c.post(f"/companies/{company_id}/ledgers", json=LEDGER))
            cmd = await b.recv()
            started = time.monotonic()
            await b.event(cmd, "job.uncertain", "uncertain", error_code="TRANSPORT_TIMEOUT", error_message="no reply from Tally")
            r = await t
            assert time.monotonic() - started < 1.5, "should not wait for the 2s timeout"
            assert r.status_code == 202 and r.json()["status"] == "UNCERTAIN"
            # Manual-review outcome from the Bridge keeps the job UNCERTAIN and records why.
            await b.event(cmd["job"]["id"], "job.uncertain", "manualreview", correlation=False, error_code="NOT_FOUND_UNPROVEN", error_message="check Tally")
            await asyncio.sleep(0.3)
            j = (await c.get(f"/jobs/{r.json()['job_id']}")).json()
            assert j["status"] == "UNCERTAIN" and "manualreview" in j["error"] and "NOT_FOUND_UNPROVEN" in j["error"]
    run(go())


def test_bridge_proved_absence_makes_an_uncertain_job_failed(server, api, ws_url, org_id):
    cid, token, company_id = setup_company(server, api, ws_url, org_id)

    async def go():
        async with FakeBridge(ws_url, token) as b, httpx.AsyncClient(base_url=server + "/api/v1", headers=api.headers, timeout=15) as c:
            t = asyncio.create_task(c.post(f"/companies/{company_id}/ledgers", json=LEDGER))
            cmd = await b.recv()
            r = await t
            assert r.json()["status"] == "UNCERTAIN"
            await b.event(cmd["job"]["id"], "job.failed", "failed", correlation=False, error_code="NOT_FOUND_SAFE_TO_RETRY", error_message="not in Tally")
            await asyncio.sleep(0.3)
            assert (await c.get(f"/jobs/{r.json()['job_id']}")).json()["status"] == "FAILED"
    run(go())


def test_one_connector_cannot_resolve_another_connectors_job(server, api, ws_url, org_id):
    cid, token, company_id = setup_company(server, api, ws_url, org_id)
    _, other_token = paired_connector(server, api)

    async def go():
        async with FakeBridge(ws_url, token) as victim, FakeBridge(ws_url, other_token) as attacker, \
                httpx.AsyncClient(base_url=server + "/api/v1", headers=api.headers, timeout=15) as c:
            t = asyncio.create_task(c.post(f"/companies/{company_id}/ledgers", json=LEDGER))
            cmd = await victim.recv()
            r = await t  # times out -> UNCERTAIN
            await attacker.event(cmd["job"]["id"], "job.completed", "success", correlation=False)
            await asyncio.sleep(0.3)
            assert (await c.get(f"/jobs/{r.json()['job_id']}")).json()["status"] == "UNCERTAIN"
    run(go())


def test_disconnect_after_send_is_uncertain_not_failed(server, api, ws_url, org_id):
    cid, token, company_id = setup_company(server, api, ws_url, org_id)

    async def go():
        async with httpx.AsyncClient(base_url=server + "/api/v1", headers=api.headers, timeout=15) as c:
            b = await FakeBridge(ws_url, token).__aenter__()
            t = asyncio.create_task(c.post(f"/companies/{company_id}/ledgers", json=LEDGER))
            await b.recv()
            await b.ws.close()
            r = await t
            assert r.status_code == 202 and r.json()["status"] == "UNCERTAIN"
    run(go())


def test_offline_connector_is_503_and_nothing_is_queued(server, api, ws_url, org_id):
    cid, token, company_id = setup_company(server, api, ws_url, org_id)
    run(asyncio.sleep(0.1))  # Allow the fake discovery socket's disconnect to reach the server.
    r = api.post(f"/companies/{company_id}/ledgers", json=LEDGER)
    assert r.status_code == 503
    assert api.get("/jobs").json() == []


# ------------------------------------------------------------------ what the Bridge cannot do

def test_unsupported_ledger_fields_are_refused_without_creating_jobs(server, api, ws_url, org_id):
    cid, token, company_id = setup_company(server, api, ws_url, org_id)

    async def go():
        async with FakeBridge(ws_url, token) as b:
            await asyncio.sleep(0.2)
            narr = api.post(f"/companies/{company_id}/ledgers", json={**LEDGER, "narration": "hello"})
            assert narr.status_code == 422
            assert api.get("/jobs").json() == []  # nothing persisted, nothing sent
            with pytest.raises(asyncio.TimeoutError):
                await b.recv(0.5)
    run(go())


def test_ledger_create_preserves_opening_balance_decimal(server, api, ws_url, org_id):
    cid, token, company_id = setup_company(server, api, ws_url, org_id)

    async def go():
        async with FakeBridge(ws_url, token) as b, httpx.AsyncClient(base_url=server + "/api/v1", headers=api.headers, timeout=15) as c:
            t = asyncio.create_task(c.post(f"/companies/{company_id}/ledgers", json={**LEDGER, "opening_balance": "-1200.50"}))
            cmd = await b.recv()
            assert cmd["job"]["ledger"] == {
                "name": "XYZ Suppliers",
                "parent": "Sundry Creditors",
                "opening_balance": "-1200.50",
            }
            await b.event(cmd, "job.accepted", "accepted")
            await b.event(cmd, "job.completed", "success")
            assert (await t).status_code == 200
    run(go())


# ------------------------------------------------------------------ robustness

def test_malformed_and_unknown_messages_do_not_drop_the_connection(server, api, ws_url, org_id):
    cid, token, company_id = setup_company(server, api, ws_url, org_id)

    async def go():
        async with FakeBridge(ws_url, token) as b, httpx.AsyncClient(base_url=server + "/api/v1", headers=api.headers, timeout=15) as c:
            await b.ws.send("not json at all")
            await b.send({"type": "totally.unknown"})
            await b.send({"type": "job.event"})  # no job id
            await b.send({"type": "job.event", "event": "job.completed", "job_id": "not-a-uuid"})
            await b.send({"type": "query.result", "ok": True})  # no correlation id
            await b.send([1, 2, 3])
            t = asyncio.create_task(c.post(f"/connectors/{cid}/companies/discover"))
            cmd = await b.recv()  # still connected and still receiving commands
            await b.reply_companies(cmd, [("g2", "Second Co")])
            assert (await t).status_code == 200
    run(go())


def test_heartbeat_is_stored_as_device_info(server, api, ws_url, org_id):
    cid, token = paired_connector(server, api)

    async def go():
        async with FakeBridge(ws_url, token) as b:
            await b.send({"type": "heartbeat", "connector_id": cid, "agent_version": "1.2.3", "status": "online",
                          "tally_instances": [], "active_companies": [{"name": "Demo Co", "company_guid": "guid-demo"}],
                          "metrics": {"pending_jobs": 0}})
            await asyncio.sleep(0.4)
    run(go())
    info = str(db_exec("select device_info from connectors where id = :i", i=uid(cid))[0][0])
    assert "guid-demo" in info and "1.2.3" in info
    # ...and an admin can read the company GUIDs back to put in the Bridge's Companies setting.
    shown = [c for c in api.get("/connectors").json() if c["id"] == cid][0]["device_info"]
    assert shown["active_companies"][0]["company_guid"] == "guid-demo"
