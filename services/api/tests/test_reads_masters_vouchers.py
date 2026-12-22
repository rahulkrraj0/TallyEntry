"""Masters (groups, stock, units, godowns, cost centres/categories, voucher types) and vouchers (all, typed, one, create, cancel)."""

import asyncio
from datetime import date, timedelta

import httpx
import pytest

from tests.data_bridge import DataBridge, entry, stock, voucher
from tests.test_bridge_integration import run, setup_company

TODAY = date.today()
D = lambda n: (TODAY - timedelta(days=n)).isoformat()  # noqa: E731


class Ctx:
    """One company, one connector, and a helper that runs HTTP calls while a DataBridge answers the connector side."""

    def __init__(self, server, api, ws_url, org_id, **bridge_data):
        self.cid, self.token, self.company_id = setup_company(server, api, ws_url, org_id)
        self.server, self.api, self.ws_url, self.data = server, api, ws_url, bridge_data

    def call(self, method: str, path: str, **kw):
        async def go():
            async with DataBridge(self.ws_url, self.token, **self.data) as bridge:
                async with httpx.AsyncClient(base_url=self.server + "/api/v1", headers=self.api.headers, timeout=20) as c:
                    r = await c.request(method, f"/companies/{self.company_id}{path}", **kw)
                    return r, bridge
        return run(go())


GROUPS = [
    {"name": "Current Assets", "parent": "", "isrevenue": "No", "isdeemedpositive": "Yes", "affectsgrossprofit": "No", "reservedname": "Current Assets"},
    {"name": "Sundry Debtors", "parent": "Current Assets", "isrevenue": "No", "isdeemedpositive": "Yes", "affectsgrossprofit": "No", "reservedname": "Sundry Debtors"},
    {"name": "North Debtors", "parent": "Sundry Debtors", "isrevenue": "No", "isdeemedpositive": "Yes", "affectsgrossprofit": "No", "reservedname": ""},
    {"name": "Sales Accounts", "parent": "", "isrevenue": "Yes", "isdeemedpositive": "No", "affectsgrossprofit": "Yes", "reservedname": "Sales Accounts"},
]
VTYPES = [
    {"name": "Sales", "parent": "", "numberingmethod": "Automatic", "isactive": "Yes"},
    {"name": "Tax Invoice", "parent": "Sales", "numberingmethod": "Manual", "isactive": "Yes"},
    {"name": "Retail Invoice", "parent": "Tax Invoice", "numberingmethod": "Automatic", "isactive": "No"},
    {"name": "Purchase", "parent": "", "numberingmethod": "Automatic", "isactive": "Yes"},
    {"name": "Journal", "parent": "", "numberingmethod": "Automatic", "isactive": ""},
]


# ------------------------------------------------------------------ masters

def test_groups_are_enriched_with_primary_group_and_nature(server, api, ws_url, org_id):
    ctx = Ctx(server, api, ws_url, org_id, masters={"group": GROUPS})
    r, bridge = ctx.call("GET", "/groups")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["total"] == 4 and [g["name"] for g in body["items"]] == ["Current Assets", "North Debtors", "Sales Accounts", "Sundry Debtors"]
    north = next(g for g in body["items"] if g["name"] == "North Debtors")
    assert north["primary_group"] == "Current Assets" and north["nature"] == "asset" and north["affects_gross_profit"] is False
    sales = next(g for g in body["items"] if g["name"] == "Sales Accounts")
    assert sales["nature"] == "income" and sales["affects_gross_profit"] is True and sales["is_reserved"] is True
    assert next(g for g in body["items"] if g["name"] == "North Debtors")["is_reserved"] is False
    q = bridge.queries("masters")[0]
    assert q["kind"] == "group" and q["company_guid"] == "guid-demo" and "from" not in q


def test_master_list_search_parent_paging_and_get_one(server, api, ws_url, org_id):
    ctx = Ctx(server, api, ws_url, org_id, masters={"group": GROUPS})
    assert [g["name"] for g in ctx.call("GET", "/groups", params={"search": "debt"})[0].json()["items"]] == ["North Debtors", "Sundry Debtors"]
    assert [g["name"] for g in ctx.call("GET", "/groups", params={"parent": "current assets"})[0].json()["items"]] == ["Sundry Debtors"]
    page = ctx.call("GET", "/groups", params={"limit": 2, "offset": 2})[0].json()
    assert page["total"] == 4 and len(page["items"]) == 2 and page["offset"] == 2
    assert ctx.call("GET", "/groups/north%20debtors")[0].json()["name"] == "North Debtors"
    assert ctx.call("GET", "/groups/Nope")[0].status_code == 404
    assert ctx.call("GET", "/groups", params={"limit": 5000})[0].status_code == 422


def test_stock_items_parse_quantities_values_and_units(server, api, ws_url, org_id):
    row = {"name": "Widget", "parent": "Hardware", "category": "", "baseunits": "Nos", "openingbalance": "10 Nos", "openingvalue": "-1000.00",
           "openingrate": "100.00/Nos", "closingbalance": "40 Nos", "closingvalue": "-4,000.00", "closingrate": "100.00/Nos", "partno": "620429"}
    ctx = Ctx(server, api, ws_url, org_id, masters={"stock_item": [row, {**row, "name": "Bare", "baseunits": "", "closingbalance": "2.500 Kg", "closingvalue": "", "closingrate": ""}]})
    r, _ = ctx.call("GET", "/stock-items")
    assert r.status_code == 200, r.text
    items = {i["name"]: i for i in r.json()["items"]}
    w = items["Widget"]
    assert w["product_code"] == "620429"
    assert w["unit"] == "Nos" and w["opening"] == {"quantity": "10", "rate": "100.00", "value": "1000.00"}
    assert w["closing"] == {"quantity": "40", "rate": "100.00", "value": "4000.00"}   # money is a decimal STRING, never a float
    assert items["Bare"]["unit"] == "Kg" and items["Bare"]["closing"]["quantity"] == "2.500" and items["Bare"]["closing"]["value"] == "0"


def test_units_godowns_cost_centres_categories_stock_groups(server, api, ws_url, org_id):
    ctx = Ctx(server, api, ws_url, org_id, masters={
        "unit": [{"name": "Nos", "issimpleunit": "Yes", "baseunits": "", "additionalunits": "", "conversion": "", "decimalplaces": "0"},
                 {"name": "Box of 12", "issimpleunit": "No", "baseunits": "Box", "additionalunits": "Nos", "conversion": "12", "decimalplaces": ""}],
        "godown": [{"name": "Main Location", "parent": ""}, {"name": "Shelf A", "parent": "Main Location"}],
        "cost_centre": [{"name": "Delhi", "parent": "", "category": "Primary Cost Category"}],
        "cost_category": [{"name": "Primary Cost Category", "allocaterevenue": "Yes", "allocatenonrevenue": "No"}],
        "stock_group": [{"name": "Hardware", "parent": ""}],
        "stock_category": [{"name": "Clothing"}],
    })
    units = {u["name"]: u for u in ctx.call("GET", "/units")[0].json()["items"]}
    assert units["Nos"]["is_simple"] is True and units["Nos"]["decimal_places"] == 0 and units["Nos"]["conversion"] is None
    assert units["Box of 12"]["is_simple"] is False and units["Box of 12"]["conversion"] == "12" and units["Box of 12"]["base_unit"] == "Box"
    assert [g["name"] for g in ctx.call("GET", "/godowns", params={"parent": "Main Location"})[0].json()["items"]] == ["Shelf A"]
    assert ctx.call("GET", "/cost-centres/Delhi")[0].json()["category"] == "Primary Cost Category"
    cat = ctx.call("GET", "/cost-categories")[0].json()["items"][0]
    assert cat["allocate_revenue"] is True and cat["allocate_non_revenue"] is False
    assert ctx.call("GET", "/stock-groups")[0].json()["items"][0]["name"] == "Hardware"
    stock_categories, _ = ctx.call("GET", "/stock-categories")
    assert stock_categories.status_code == 200, stock_categories.text
    assert stock_categories.json()["items"][0]["name"] == "Clothing"


def test_voucher_types_resolve_their_base_type(server, api, ws_url, org_id):
    ctx = Ctx(server, api, ws_url, org_id, masters={"voucher_type": VTYPES})
    types = {t["name"]: t for t in ctx.call("GET", "/voucher-types")[0].json()["items"]}
    assert types["Sales"]["base_type"] == "Sales" and types["Tax Invoice"]["base_type"] == "Sales"
    assert types["Retail Invoice"]["base_type"] == "Sales" and types["Retail Invoice"]["is_active"] is False
    assert types["Journal"]["is_active"] is True    # blank means active


def test_master_reads_are_authorised_and_connector_state_is_respected(server, api, ws_url, org_id):
    ctx = Ctx(server, api, ws_url, org_id)
    other = httpx.get(server + f"/api/v1/companies/{ctx.company_id}/groups")
    assert other.status_code == 401
    # connector paired but not connected -> 503, nothing queued
    r = api.get(f"/companies/{ctx.company_id}/groups")
    assert r.status_code == 503
    assert api.get("/companies/00000000-0000-0000-0000-000000000000/groups").status_code == 404


def test_bridge_failure_is_reported_not_swallowed(server, api, ws_url, org_id):
    ctx = Ctx(server, api, ws_url, org_id)

    async def go():
        from tests.fake_bridge import FakeBridge
        async with FakeBridge(ctx.ws_url, ctx.token) as b, httpx.AsyncClient(base_url=server + "/api/v1", headers=api.headers, timeout=15) as c:
            t = asyncio.create_task(c.get(f"/companies/{ctx.company_id}/stock-items"))
            cmd = await b.recv()
            await b.send({"type": "query.result", "correlation_id": cmd["correlation_id"], "query": "masters", "ok": False,
                          "error_code": "RESULT_TOO_LARGE", "error_message": "The result is larger than the connection allows."})
            r = await t
            assert r.status_code == 422 and "larger than the connection" in r.json()["detail"]
    run(go())


# ------------------------------------------------------------------ vouchers

SALE = lambda g, n, day, amt, party="ABC Traders", vt="Sales", **kw: voucher(  # noqa: E731
    g, vt, n, day, [entry(party, amt, True), entry("Sales Account", amt, False)], party=party, **kw)
BOOK = [
    SALE("g-001", "S-1", D(3), "1000.00", narration="First sale", reference="PO-77"),
    SALE("g-002", "S-2", D(2), "250.50", vt="Tax Invoice", party="Zed Corp"),
    SALE("g-003", "S-3", D(40), "999.00"),
    voucher("g-004", "Purchase", "P-1", D(2), [entry("Purchases", "400.00", True), entry("Vendor", "400.00", False)], party="Vendor"),
    voucher("g-005", "Journal", "J-1", D(1), [entry("Rent", "50.00", True), entry("Cash", "50.00", False)],
            inventory=[stock("Widget", "5", "10", "50.00", False)]),
]


def test_all_vouchers_default_period_and_summary_shape(server, api, ws_url, org_id):
    ctx = Ctx(server, api, ws_url, org_id, vouchers=BOOK)
    r, bridge = ctx.call("GET", "/vouchers")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["from_date"] == D(30) and body["to_date"] == D(0)          # last 31 days, echoed back
    assert [v["number"] for v in body["items"]] == ["S-1", "P-1", "S-2", "J-1"]      # by date, then number
    assert body["total"] == 4                                                # S-3 (40 days ago) is outside the window
    first = next(v for v in body["items"] if v["number"] == "S-1")
    assert first["amount"] == "1000.00" and first["party"] == "ABC Traders" and first["reference"] == "PO-77"
    assert first["date"] == D(3) and first["is_cancelled"] is False and "entries" not in first
    q = bridge.queries("vouchers")[0]
    assert q["from"] == D(30) and q["to"] == D(0) and q["include_entries"] is False and q["limit"] == 100


def test_voucher_filters_period_paging_search_and_entries(server, api, ws_url, org_id):
    ctx = Ctx(server, api, ws_url, org_id, vouchers=BOOK)
    wide = {"from": D(100), "to": D(0)}
    assert ctx.call("GET", "/vouchers", params=wide)[0].json()["total"] == 5
    assert ctx.call("GET", "/vouchers", params={**wide, "type": ["sales", "Journal"]})[0].json()["total"] == 3
    assert [v["number"] for v in ctx.call("GET", "/vouchers", params={**wide, "ledger": "Cash"})[0].json()["items"]] == ["J-1"]
    page = ctx.call("GET", "/vouchers", params={**wide, "limit": 2, "offset": 1})[0].json()
    assert page["total"] == 5 and len(page["items"]) == 2 and page["offset"] == 1
    # free-text search covers number, reference, party and narration, and pages over the matches
    found = ctx.call("GET", "/vouchers", params={**wide, "search": "po-77"})[0].json()
    assert found["total"] == 1 and found["items"][0]["number"] == "S-1"
    assert ctx.call("GET", "/vouchers", params={**wide, "search": "first SALE"})[0].json()["total"] == 1
    assert ctx.call("GET", "/vouchers", params={**wide, "search": "zed"})[0].json()["items"][0]["number"] == "S-2"
    detail = ctx.call("GET", "/vouchers", params={**wide, "include_entries": "true", "type": "Journal"})[0].json()["items"][0]
    assert detail["entries"] == [
        {"ledger": "Rent", "amount": "50.00", "side": "Dr", "has_bill_allocation": False, "bill_allocations": []},
        {"ledger": "Cash", "amount": "50.00", "side": "Cr", "has_bill_allocation": False, "bill_allocations": []},
    ]
    assert detail["inventory"][0]["direction"] == "out" and detail["inventory"][0]["quantity"] == "5"
    assert ctx.call("GET", "/vouchers", params={"from": D(0), "to": D(5)})[0].status_code == 422
    assert ctx.call("GET", "/vouchers", params={"limit": 501})[0].status_code == 422
    assert ctx.call("GET", "/vouchers", params={"from": "not-a-date"})[0].status_code == 422


def test_get_one_voucher_with_lines_and_404(server, api, ws_url, org_id):
    inventory_line = {**stock("Widget", "5", "1", "5", False), "accounting_ledger": "Sales Account"}
    ctx = Ctx(server, api, ws_url, org_id, vouchers=[
        voucher("g-edit", "Sales", "S-1", D(1), [entry("Cash", "10.00", True), entry("Sales Account", "5.00", False)],
                inventory=[inventory_line])
    ])
    r, bridge = ctx.call("GET", "/vouchers/g-edit")
    assert r.status_code == 200, r.text
    assert r.json()["number"] == "S-1" and len(r.json()["entries"]) == 2 and r.json()["inventory"][0]["stock_item"] == "Widget"
    assert r.json()["inventory"][0]["accounting_ledger"] == "Sales Account"
    q = bridge.queries("vouchers")[0]
    assert q["guid"] == "g-edit" and q["include_entries"] is True and q["from"] == "2000-01-01"
    assert ctx.call("GET", "/vouchers/does-not-exist")[0].status_code == 404


def test_typed_lists_include_custom_voucher_types_of_the_family(server, api, ws_url, org_id):
    ctx = Ctx(server, api, ws_url, org_id, vouchers=BOOK, masters={"voucher_type": VTYPES})
    r, bridge = ctx.call("GET", "/sales", params={"from": D(100), "to": D(0)})
    assert r.status_code == 200, r.text
    assert sorted(v["number"] for v in r.json()["items"]) == ["S-1", "S-2", "S-3"]       # "Tax Invoice" derives from Sales
    assert sorted(bridge.queries("vouchers")[0]["voucher_types"]) == ["Retail Invoice", "Sales", "Tax Invoice"]
    assert [v["number"] for v in ctx.call("GET", "/purchases", params={"from": D(100)})[0].json()["items"]] == ["P-1"]
    assert [v["number"] for v in ctx.call("GET", "/journals", params={"from": D(100)})[0].json()["items"]] == ["J-1"]
    for segment in ("payments", "receipts", "contras", "credit-notes", "debit-notes"):
        r = ctx.call("GET", f"/{segment}", params={"from": D(100)})[0]
        assert r.status_code == 200 and r.json()["total"] == 0, segment


def test_create_a_typed_voucher_goes_through_the_job_path(server, api, ws_url, org_id):
    ctx = Ctx(server, api, ws_url, org_id, masters={"voucher_type": VTYPES})
    body = {"date": D(0), "narration": "Walk-in", "lines": [
        {"ledger": "ABC Traders", "amount": "1180.00", "is_debit": True, "is_party": True},
        {"ledger": "Sales Account", "amount": "1000.00", "is_debit": False},
        {"ledger": "Output GST", "amount": "180.00", "is_debit": False}]}
    r, bridge = ctx.call("POST", "/sales", json=body)
    assert r.status_code == 200 and r.json()["status"] == "SUCCEEDED", r.text
    job = [c for c in bridge.commands if c["type"] == "job"][0]["job"]
    assert job["operation"] == "create_voucher" and job["company_guid"] == "guid-demo" and job["company_name"] == "Demo Co"
    v = job["voucher"]
    assert v["voucher_type"] == "Sales" and v["date"] == D(0) and v["reference"].startswith("WEB-") and v["narration"] == "Walk-in"
    assert v["lines"][0] == {"ledger": "ABC Traders", "amount": "1180.00", "is_debit": True, "is_party": True, "bill_ref": None}
    assert job["id"] == job["idempotency_key"]


def test_purchase_voucher_carries_our_number_and_seller_reference_separately(server, api, ws_url, org_id):
    ctx = Ctx(server, api, ws_url, org_id, masters={"voucher_type": VTYPES})
    response, bridge = ctx.call("POST", "/purchases", json={
        "date": D(0),
        "auto_number": False,
        "voucher_number": "MY-PUR-17",
        "supplier_reference": "SELLER-INV-42",
        "lines": [
            {"ledger": "ABC Traders", "amount": "100.00", "is_debit": True, "is_party": True},
            {"ledger": "Purchase Account", "amount": "100.00", "is_debit": False},
        ],
    })
    assert response.status_code == 200, response.text
    job = [command for command in bridge.commands if command["type"] == "job"][0]["job"]
    voucher_payload = job["voucher"]
    assert voucher_payload["voucher_number"] == "MY-PUR-17"
    assert voucher_payload["supplier_reference"] == "SELLER-INV-42"


def test_create_voucher_validation_and_family_rules(server, api, ws_url, org_id):
    ctx = Ctx(server, api, ws_url, org_id, masters={"voucher_type": VTYPES})
    line = lambda l, a, d, **k: {"ledger": l, "amount": a, "is_debit": d, **k}  # noqa: E731
    ok = [line("A", "10.00", True), line("B", "10.00", False)]
    assert ctx.call("POST", "/sales", json={"date": D(0), "lines": [line("A", "10.00", True), line("B", "9.00", False)]})[0].status_code == 422   # unbalanced
    assert ctx.call("POST", "/sales", json={"date": D(0), "lines": [line("A", "10.001", True), line("B", "10.001", False)]})[0].status_code == 422  # precision
    assert ctx.call("POST", "/sales", json={"date": D(0), "lines": [line("A", "0", True), line("B", "0", False)]})[0].status_code == 422
    assert ctx.call("POST", "/sales", json={"date": D(0), "lines": ok[:1]})[0].status_code == 422                                              # one line
    assert ctx.call("POST", "/sales", json={"date": D(0), "lines": [line("A", "10", True, is_party=True), line("B", "10", False, is_party=True)]})[0].status_code == 422
    wrong = ctx.call("POST", "/sales", json={"date": D(0), "voucher_type": "Journal", "lines": ok})[0]
    assert wrong.status_code == 422 and "not a Sales voucher type" in wrong.json()["detail"]
    custom, bridge = ctx.call("POST", "/sales", json={"date": D(0), "voucher_type": "tax invoice", "lines": ok})
    assert custom.status_code == 200 and [c for c in bridge.commands if c["type"] == "job"][0]["job"]["voucher"]["voucher_type"] == "tax invoice"
    mapped, bridge = ctx.call("POST", "/sales", json={
        "date": D(0),
        "lines": [
            line("Cash", "500.00", True),
            line("Sales Acc", "100.00", False),
        ],
        "inventory": [{
            "stock_item": "Bra Cam",
            "quantity": "1",
            "unit": "doz",
            "rate": "400",
            "amount": "400",
            "direction": "out",
            "accounting_ledger": "Sales Acc",
        }],
    })
    assert mapped.status_code == 200, mapped.text
    mapped_voucher = [c for c in bridge.commands if c["type"] == "job"][0]["job"]["voucher"]
    assert mapped_voucher["lines"][-1]["is_inventory_accounting"] is True
    assert mapped_voucher["inventory"][0]["accounting_ledger"] == "Sales Acc"
    mismatched_allocation = ctx.call("POST", "/sales", json={
        "date": D(0),
        "lines": [
            line("Cash", "500.00", True),
            line("Sales Acc", "100.00", False),
        ],
        "inventory": [{
            "stock_item": "Bra Cam",
            "quantity": "1",
            "unit": "doz",
            "rate": "399",
            "amount": "399",
            "direction": "out",
            "accounting_ledger": "Sales Acc",
        }],
    })[0]
    assert mismatched_allocation.status_code == 422
    assert ctx.call("POST", "/vouchers", json={"date": D(0), "lines": ok})[0].status_code == 422                                          # untyped needs a type
    generic, bridge = ctx.call("POST", "/vouchers", json={"date": D(0), "voucher_type": "Journal", "reference": "J-REF-1", "lines": ok})
    assert generic.status_code == 200 and [c for c in bridge.commands if c["type"] == "job"][0]["job"]["voucher"]["reference"] == "J-REF-1"
    numbered_with_auto = ctx.call("POST", "/purchases", json={
        "date": D(0), "auto_number": True, "voucher_number": "MY-PUR-17", "lines": ok
    })[0]
    assert numbered_with_auto.status_code == 422


def test_voucher_create_failure_and_cancel(server, api, ws_url, org_id):
    ctx = Ctx(server, api, ws_url, org_id, masters={"voucher_type": VTYPES}, job_status="failed")
    r, _ = ctx.call("POST", "/journals", json={"date": D(0), "lines": [{"ledger": "X", "amount": "5", "is_debit": True}, {"ledger": "Y", "amount": "5", "is_debit": False}]})
    assert r.status_code == 422 and r.json()["status"] == "FAILED" and "does not exist" in r.json()["error"]
    ctx2 = Ctx(server, api, ws_url, org_id)
    r, bridge = ctx2.call("POST", "/vouchers/g-001/cancel", json={"voucher_type": "Sales"})
    job = [c for c in bridge.commands if c["type"] == "job"][0]["job"]
    assert r.status_code == 200 and job["operation"] == "cancel_voucher" and job["voucher_guid"] == "g-001" and job["voucher_type"] == "Sales"


def test_voucher_edit_sends_accounting_and_inventory_lines_to_bridge(server, api, ws_url, org_id):
    base_entries = [entry("ABC Traders", "100.00", True), entry("Sales Account", "100.00", False)]
    with_bill = [
        {
            **base_entries[0],
            "has_bill_allocation": True,
            "bill_allocations": [{"name": "INV-1", "bill_type": "Agst Ref", "amount": "100.00"}],
        },
        base_entries[1],
    ]
    ctx = Ctx(server, api, ws_url, org_id, vouchers=[
        voucher("g-edit", "Sales", "S-1", D(1), with_bill, party="ABC Traders",
                inventory=[stock("Widget", "1", "100", "100", False, batch_name="OLD-LOT")], remote_id="tallyentry-edit-id")
    ])
    detail = ctx.call("GET", "/vouchers/g-edit")[0].json()
    assert detail["remote_id"] == "tallyentry-edit-id"
    assert detail["inventory"][0]["batch_name"] == "OLD-LOT"
    response, bridge = ctx.call("PATCH", "/vouchers/g-edit", json={
        "voucher_type": "Sales",
        "date": D(1),
        "narration": "Updated",
        "lines": [
            {
                "ledger": "ABC Traders", "amount": "100.00", "is_debit": True, "is_party": True,
                "bill_allocations": [{"name": "INV-1", "bill_type": "Agst Ref", "amount": "100.00"}],
            },
            {"ledger": "Sales Account", "amount": "100.00", "is_debit": False},
        ],
        "inventory": [{
            "stock_item": "Widget", "godown": "Main Location", "batch_name": "LOT-1", "quantity": "1", "unit": "Nos",
            "rate": "100", "amount": "100", "direction": "out",
        }],
    })
    assert response.status_code == 200, response.text
    job = next(command["job"] for command in bridge.commands if command["type"] == "job")
    assert job["operation"] == "update_voucher" and job["voucher_guid"] == "g-edit"
    assert job["voucher"]["narration"] == "Updated"
    assert job["voucher"]["inventory"] == [{
        "stock_item": "Widget", "godown": "Main Location", "batch_name": "LOT-1", "quantity": "1",
        "unit": "Nos", "rate": "100", "amount": "100", "direction": "out",
    }]
