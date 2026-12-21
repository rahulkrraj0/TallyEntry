"""Inventory and report endpoints against a small set of books whose arithmetic is worked out by hand (see BOOK below).

Opening (Dr negative, Cr positive):  Cash -1000, HDFC Bank -5000, ABC Traders -2000 | Vendor +3000, Capital +5000   (8000 = 8000)
Period:  S-1 sale 1000 (ABC Dr / Sales Cr)   P-1 purchase 400 (Purchases Dr / Vendor Cr)   R-1 receipt 600 (Bank Dr / ABC Cr)
         PAY-1 rent 100 (Rent Dr / Cash Cr)   R-2 interest 50 (Bank Dr / Interest Cr)
Closing: Cash -900, Bank -5650, ABC -2400 | Vendor +3400, Capital +5000 | Sales +1000, Purchases -400, Rent -100, Interest +50
         Dr 9450 = Cr 9450.  Gross profit 600, net profit 550.  Assets 8950 = Liabilities 5000 + 3400 + profit 550.
"""

from datetime import date, timedelta
from decimal import Decimal

from tests.data_bridge import entry, stock, voucher
from tests.test_reads_masters_vouchers import Ctx, VTYPES

TODAY = date.today()
D = lambda n: (TODAY - timedelta(days=n)).isoformat()  # noqa: E731


def g(name, parent="", revenue="No", deemed="Yes", direct="No"):
    return {"name": name, "parent": parent, "isrevenue": revenue, "isdeemedpositive": deemed, "affectsgrossprofit": direct, "reservedname": name}


GROUPS = [
    g("Capital Account", deemed="No"), g("Current Liabilities", deemed="No"), g("Sundry Creditors", "Current Liabilities", deemed="No"),
    g("Current Assets"), g("Cash-in-Hand", "Current Assets"), g("Bank Accounts", "Current Assets"), g("Sundry Debtors", "Current Assets"),
    g("Sales Accounts", revenue="Yes", deemed="No", direct="Yes"), g("Purchase Accounts", revenue="Yes", direct="Yes"),
    g("Indirect Expenses", revenue="Yes"), g("Indirect Incomes", revenue="Yes", deemed="No"),
    g("Petty Cash Group", "Cash-in-Hand"),
]


def ledger(name, parent, opening, closing):
    return {"name": name, "parent": parent, "openingbalance": opening, "closingbalance": closing}


LEDGERS = [
    ledger("Cash", "Cash-in-Hand", "-1000.00", "-900.00"), ledger("HDFC Bank", "Bank Accounts", "-5000.00", "-5650.00"),
    ledger("ABC Traders", "Sundry Debtors", "-2000.00", "-2400.00"), ledger("Vendor", "Sundry Creditors", "3000.00", "3400.00"),
    ledger("Capital", "Capital Account", "5000.00", "5000.00"), ledger("Sales Account", "Sales Accounts", "0", "1000.00"),
    ledger("Purchases", "Purchase Accounts", "0", "-400.00"), ledger("Rent", "Indirect Expenses", "0", "-100.00"),
    ledger("Interest", "Indirect Incomes", "0", "50.00"), ledger("Dormant", "Sundry Debtors", "0", "0"),
]
VOUCHERS = [
    voucher("g-s1", "Sales", "S-1", D(10), [entry("ABC Traders", "1000.00", True), entry("Sales Account", "1000.00", False)], party="ABC Traders"),
    voucher("g-p1", "Purchase", "P-1", D(9), [entry("Purchases", "400.00", True), entry("Vendor", "400.00", False)], party="Vendor"),
    voucher("g-r1", "Receipt", "R-1", D(8), [entry("HDFC Bank", "600.00", True), entry("ABC Traders", "600.00", False)], party="ABC Traders"),
    voucher("g-y1", "Payment", "PAY-1", D(7), [entry("Rent", "100.00", True), entry("Cash", "100.00", False)], narration="Office rent"),
    voucher("g-r2", "Receipt", "R-2", D(6), [entry("HDFC Bank", "50.00", True), entry("Interest", "50.00", False)]),
]
BASE = {"group": GROUPS, "ledger": LEDGERS, "voucher_type": VTYPES}


def ctx_for(server, api, ws_url, org_id, *, masters=None, vouchers=None):
    return Ctx(server, api, ws_url, org_id, masters={**BASE, **(masters or {})}, vouchers=VOUCHERS if vouchers is None else vouchers)


def dec(x):
    return Decimal(x)


# ------------------------------------------------------------------ reports

def test_trial_balance_groups_totals_and_zero_hiding(server, api, ws_url, org_id):
    r, bridge = ctx_for(server, api, ws_url, org_id).call("GET", "/reports/trial-balance", params={"from": "2026-04-01", "to": "2026-11-30"})
    assert r.status_code == 200, r.text
    tb = r.json()
    assert dec(tb["total_debit"]) == 9450 and dec(tb["total_credit"]) == 9450 and tb["balanced"] is True and dec(tb["difference"]) == 0
    assert [x["group"] for x in tb["groups"]] == ["Capital Account", "Current Liabilities", "Current Assets", "Sales Accounts", "Purchase Accounts", "Indirect Incomes", "Indirect Expenses"]
    assets = next(x for x in tb["groups"] if x["group"] == "Current Assets")
    assert assets["nature"] == "asset" and assets["closing"] == {"amount": "8950.00", "side": "Dr"}     # 900 + 5650 + 2400
    assert "Dormant" not in {l["name"] for x in tb["groups"] for l in x["ledgers"]}                    # zero ledgers hidden
    abc = next(l for x in tb["groups"] for l in x["ledgers"] if l["name"] == "ABC Traders")
    assert abc["opening"] == {"amount": "2000.00", "side": "Dr"} and abc["closing"] == {"amount": "2400.00", "side": "Dr"} and abc["group"] == "Sundry Debtors"
    q = [c for c in bridge.queries("masters") if c["kind"] == "ledger"][0]
    assert "from" not in q and q["to"] == "2026-11-30"                                                  # avoid TallyPrime SVFROMDATE hang
    shown = ctx_for(server, api, ws_url, org_id).call("GET", "/reports/trial-balance", params={"hide_zero": "false"})[0].json()
    assert "Dormant" in {l["name"] for x in shown["groups"] for l in x["ledgers"]}


def test_trial_balance_reports_an_imbalance_instead_of_hiding_it(server, api, ws_url, org_id):
    skewed = [*LEDGERS[:-2], ledger("Interest", "Indirect Incomes", "0", "75.00"), ledger("Dormant", "Sundry Debtors", "0", "0")]
    tb = ctx_for(server, api, ws_url, org_id, masters={"ledger": skewed}).call("GET", "/reports/trial-balance")[0].json()
    assert tb["balanced"] is False and dec(tb["difference"]) == -25


def test_profit_and_loss_without_stock(server, api, ws_url, org_id):
    r, _ = ctx_for(server, api, ws_url, org_id).call("GET", "/reports/profit-loss")
    assert r.status_code == 200, r.text
    pl = r.json()
    assert [(x["group"], dec(x["amount"])) for x in pl["direct_income"]] == [("Sales Accounts", 1000)]
    assert [(x["group"], dec(x["amount"])) for x in pl["direct_expense"]] == [("Purchase Accounts", 400)]
    assert [(x["group"], dec(x["amount"])) for x in pl["indirect_expense"]] == [("Rent" if False else "Indirect Expenses", 100)]
    assert dec(pl["gross_profit"]) == 600 and dec(pl["net_profit"]) == 550
    assert dec(pl["total_indirect_income"]) == 50 and dec(pl["opening_stock"]) == 0 and dec(pl["closing_stock"]) == 0
    assert pl["direct_income"][0]["ledgers"] == [{"name": "Sales Account", "amount": "1000.00"}]


STOCK = [{"name": "Widget", "parent": "Hardware", "baseunits": "Nos", "openingbalance": "10 Nos", "openingvalue": "-1000.00", "openingrate": "100.00/Nos",
          "closingbalance": "15 Nos", "closingvalue": "-1500.00", "closingrate": "100.00/Nos", "category": ""}]


def test_profit_and_loss_includes_the_stock_movement(server, api, ws_url, org_id):
    pl = ctx_for(server, api, ws_url, org_id, masters={"stock_item": STOCK}).call("GET", "/reports/profit-loss")[0].json()
    assert dec(pl["opening_stock"]) == 1000 and dec(pl["closing_stock"]) == 1500
    assert dec(pl["gross_profit"]) == (1000 + 1500) - (400 + 1000) == 1100        # sales + closing stock - purchases - opening stock
    assert dec(pl["net_profit"]) == 1050


def test_p_and_l_uses_the_period_movement_not_the_closing_balance(server, api, ws_url, org_id):
    carried = [*LEDGERS[:5], ledger("Sales Account", "Sales Accounts", "300.00", "1000.00"), *LEDGERS[6:]]   # 300 already booked before the period
    pl = ctx_for(server, api, ws_url, org_id, masters={"ledger": carried}).call("GET", "/reports/profit-loss")[0].json()
    assert dec(pl["total_direct_income"]) == 700


def test_balance_sheet_balances_and_carries_the_profit(server, api, ws_url, org_id):
    r, _ = ctx_for(server, api, ws_url, org_id).call("GET", "/reports/balance-sheet", params={"as_on": D(0)})
    assert r.status_code == 200, r.text
    bs = r.json()
    assert dec(bs["net_profit"]) == 550 and dec(bs["total_assets"]) == 8950 and dec(bs["total_liabilities"]) == 8950
    assert bs["balanced"] is True and dec(bs["difference"]) == 0 and bs["unclassified"] == []
    assert {x["group"]: dec(x["amount"]) for x in bs["liabilities"]} == {"Capital Account": 5000, "Current Liabilities": 3400, "Profit & Loss A/c (current period)": 550}
    assert {x["group"]: dec(x["amount"]) for x in bs["assets"]} == {"Current Assets": 8950}


def test_balance_sheet_with_stock_balances_only_when_the_books_include_it(server, api, ws_url, org_id):
    with_capital = [*LEDGERS[:4], ledger("Capital", "Capital Account", "6000.00", "6000.00"), *LEDGERS[5:]]    # capital funds the 1000 of opening stock
    ok = ctx_for(server, api, ws_url, org_id, masters={"stock_item": STOCK, "ledger": with_capital}).call("GET", "/reports/balance-sheet")[0].json()
    assert dec(ok["net_profit"]) == 1050 and dec(ok["total_assets"]) == dec(ok["total_liabilities"]) == 10450 and ok["balanced"] is True
    assert any(x["group"] == "Closing Stock" and dec(x["amount"]) == 1500 for x in ok["assets"])
    bad = ctx_for(server, api, ws_url, org_id, masters={"stock_item": STOCK}).call("GET", "/reports/balance-sheet")[0].json()
    assert bad["balanced"] is False and dec(bad["difference"]) == 1000       # opening stock with no matching capital: reported, not hidden


def test_balance_sheet_flags_groups_it_cannot_classify(server, api, ws_url, org_id):
    extra = [*LEDGERS, ledger("Mystery", "Ghost Group", "0", "-10.00")]
    bs = ctx_for(server, api, ws_url, org_id, masters={"ledger": extra}).call("GET", "/reports/balance-sheet")[0].json()
    assert bs["balanced"] is False and bs["unclassified"][0]["group"] == "Ghost Group"


def test_balance_sheet_ignores_tally_builtin_profit_and_loss_ledger(server, api, ws_url, org_id):
    extra = [*LEDGERS, ledger("Profit & Loss A/c", "Primary", "0", "550.00")]
    bs = ctx_for(server, api, ws_url, org_id, masters={"ledger": extra}).call("GET", "/reports/balance-sheet")[0].json()
    assert bs["unclassified"] == [] and bs["balanced"] is True and dec(bs["difference"]) == 0


def test_ledger_report_running_balance_and_reconciliation(server, api, ws_url, org_id):
    r, bridge = ctx_for(server, api, ws_url, org_id).call("GET", "/reports/ledger", params={"ledger": "abc traders", "from": D(10), "to": D(4)})
    assert r.status_code == 200, r.text
    st = r.json()
    assert st["total"] == 2
    assert [item["number"] for item in st["items"]] == ["S-1", "R-1"]
    assert st["limit"] == 100 and st["offset"] == 0
    query = bridge.queries("vouchers")[0]
    assert query["ledger"] == "abc traders" and query["include_entries"] is False and query["ledger_statement"] is False


def test_ledger_report_defaults_to_the_all_vouchers_window(server, api, ws_url, org_id):
    r, bridge = ctx_for(server, api, ws_url, org_id).call("GET", "/reports/ledger", params={"ledger": "ABC Traders"})
    assert r.status_code == 200, r.text
    expected_from = (TODAY - timedelta(days=30)).isoformat()
    assert r.json()["from_date"] == expected_from
    assert r.json()["to_date"] == TODAY.isoformat()
    query = bridge.queries("vouchers")[0]
    assert query["from"] == expected_from and query["to"] == TODAY.isoformat()


def test_ledger_report_uses_all_voucher_pagination(server, api, ws_url, org_id):
    transactions = [
        voucher(
            f"g-{index:02}",
            "Journal",
            f"TX-{index:02}",
            D(0),
            [entry("ABC Traders", "100.00", True), entry("Sales Account", "100.00", False)],
        )
        for index in range(12)
    ]
    response, bridge = ctx_for(server, api, ws_url, org_id, vouchers=transactions).call(
        "GET", "/reports/ledger",
        params={"ledger": "ABC Traders", "limit": 5, "offset": 5},
    )
    assert response.status_code == 200, response.text
    assert response.json()["limit"] == 5
    assert response.json()["offset"] == 5
    query = bridge.queries("vouchers")[0]
    assert query["ledger"] == "ABC Traders"
    assert query["include_entries"] is False


def test_ledger_report_accepts_a_long_range_and_resolves_the_period(server, api, ws_url, org_id):
    r, bridge = ctx_for(server, api, ws_url, org_id).call(
        "GET", "/reports/ledger",
        params={"ledger": "ABC Traders", "from": (TODAY - timedelta(days=233)).isoformat(), "to": TODAY.isoformat()},
    )
    assert r.status_code == 200, r.text
    query = bridge.queries("vouchers")[0]
    assert query["ledger"] == "ABC Traders"
    assert query["from"] == (TODAY - timedelta(days=233)).isoformat()
    assert query["to"] == TODAY.isoformat()


def test_cash_book_and_bank_book_cover_sub_groups(server, api, ws_url, org_id):
    petty = [*LEDGERS, ledger("Petty Cash", "Petty Cash Group", "0", "0")]
    cash = ctx_for(server, api, ws_url, org_id, masters={"ledger": petty}).call("GET", "/reports/cash-book", params={"from": D(30)})[0].json()
    assert [b["ledger"] for b in cash["books"]] == ["Cash", "Petty Cash"]
    c = cash["books"][0]
    assert c["opening"]["amount"] == "1000.00" and c["lines"][0]["credit"] == "100.00" and c["closing"] == {"amount": "900.00", "side": "Dr"} and c["reconciles"] is True
    bank = ctx_for(server, api, ws_url, org_id).call("GET", "/reports/bank-book", params={"from": D(30)})[0].json()
    b = bank["books"][0]
    assert [x["ledger"] for x in bank["books"]] == ["HDFC Bank"] and [l["voucher_number"] for l in b["lines"]] == ["R-1", "R-2"]
    assert b["closing"] == {"amount": "5650.00", "side": "Dr"} and b["reconciles"] is True
    _, cash_bridge = ctx_for(server, api, ws_url, org_id, masters={"ledger": petty}).call(
        "GET", "/reports/cash-book", params={"from": D(30)}
    )
    cash_queries = cash_bridge.queries("vouchers")
    assert {q["ledger"] for q in cash_queries} == {"Cash", "Petty Cash"}
    assert all(q["include_entries"] is True and q["ledger_statement"] is True for q in cash_queries)
    _, bank_bridge = ctx_for(server, api, ws_url, org_id).call("GET", "/reports/bank-book", params={"from": D(30)})
    bank_queries = bank_bridge.queries("vouchers")
    assert len(bank_queries) == 1 and bank_queries[0]["ledger"] == "HDFC Bank"
    assert bank_queries[0]["include_entries"] is True and bank_queries[0]["ledger_statement"] is True
    none = ctx_for(server, api, ws_url, org_id, masters={"ledger": [LEDGERS[2]]}).call("GET", "/reports/cash-book")[0].json()
    assert none["books"] == []


def test_receivables_and_payables(server, api, ws_url, org_id):
    ledgers = [*LEDGERS, ledger("Advance Co", "Sundry Debtors", "0", "500.00")]            # a credit balance under debtors = advance received
    rec = ctx_for(server, api, ws_url, org_id, masters={"ledger": ledgers}).call("GET", "/reports/receivables")[0].json()
    assert [(p["name"], dec(p["due"])) for p in rec["parties"]] == [("ABC Traders", 2400), ("Advance Co", -500)]       # Dormant (0) hidden
    assert dec(rec["total_due"]) == 2400 and dec(rec["total_advance"]) == 500 and dec(rec["net_due"]) == 1900
    assert rec["parties"][0]["outstanding"] == {"amount": "2400.00", "side": "Dr"} and rec["parties"][1]["outstanding"]["side"] == "Cr"
    pay = ctx_for(server, api, ws_url, org_id).call("GET", "/reports/payables", params={"as_on": D(0)})[0]
    body = pay.json()
    assert pay.status_code == 200 and [(p["name"], dec(p["due"])) for p in body["parties"]] == [("Vendor", 3400)] and body["kind"] == "payable"


def test_sales_and_purchase_registers(server, api, ws_url, org_id):
    month = lambda n: (TODAY - timedelta(days=n)).isoformat()[:7]  # noqa: E731
    extra = [*VOUCHERS,
             voucher("g-s2", "Tax Invoice", "S-2", D(5), [entry("ABC Traders", "250.50", True), entry("Sales Account", "250.50", False)]),
             voucher("g-s3", "Sales", "S-3", D(4), [entry("ABC Traders", "99.00", True), entry("Sales Account", "99.00", False)], cancelled=True)]
    sr = ctx_for(server, api, ws_url, org_id, vouchers=extra).call("GET", "/reports/sales-register", params={"from": D(30)})[0].json()
    assert [v["number"] for v in sr["items"]] == ["S-1", "S-2", "S-3"] and sr["total"] == 3
    assert dec(sr["total_amount"]) == dec("1250.50") and sr["cancelled_count"] == 1          # custom type included, cancelled excluded from totals
    assert sum(m["count"] for m in sr["monthly"]) == 2 and sum(dec(m["amount"]) for m in sr["monthly"]) == dec("1250.50")
    assert all(m["month"] in {month(10), month(5)} for m in sr["monthly"])
    pr = ctx_for(server, api, ws_url, org_id).call("GET", "/reports/purchase-register", params={"from": D(30)})[0].json()
    assert [v["number"] for v in pr["items"]] == ["P-1"] and dec(pr["total_amount"]) == 400 and pr["kind"] == "purchases"


def test_daybook_for_a_day_and_a_range(server, api, ws_url, org_id):
    day = ctx_for(server, api, ws_url, org_id).call("GET", "/reports/daybook", params={"date": D(8)})[0].json()
    assert day["from_date"] == day["to_date"] == D(8) and [v["number"] for v in day["items"]] == ["R-1"]
    assert day["totals_by_type"] == [{"voucher_type": "Receipt", "count": 1, "amount": "600.00"}] and dec(day["total_amount"]) == 600
    rng = ctx_for(server, api, ws_url, org_id).call("GET", "/reports/daybook", params={"from": D(10), "to": D(6), "limit": 2})[0].json()
    assert rng["total"] == 5 and len(rng["items"]) == 2 and dec(rng["total_amount"]) == 2150
    assert {t["voucher_type"]: t["count"] for t in rng["totals_by_type"]} == {"Payment": 1, "Purchase": 1, "Receipt": 2, "Sales": 1}
    today = ctx_for(server, api, ws_url, org_id).call("GET", "/reports/daybook")[0].json()
    assert today["from_date"] == today["to_date"] == TODAY.isoformat() and today["total"] == 0
    assert ctx_for(server, api, ws_url, org_id).call("GET", "/reports/daybook", params={"from": D(1), "to": D(5)})[0].status_code == 422


# ------------------------------------------------------------------ inventory

ITEMS = [
    {"name": "Widget", "parent": "Hardware", "baseunits": "Nos", "openingbalance": "10 Nos", "openingvalue": "-1000.00", "openingrate": "100.00/Nos",
     "closingbalance": "15 Nos", "closingvalue": "-1500.00", "closingrate": "100.00/Nos", "category": ""},
    {"name": "Gadget", "parent": "Hardware", "baseunits": "Nos", "openingbalance": "0 Nos", "openingvalue": "", "openingrate": "",
     "closingbalance": "5 Nos", "closingvalue": "-500.00", "closingrate": "100.00/Nos", "category": ""},
    {"name": "Cable", "parent": "", "baseunits": "Mtr", "openingbalance": "100 Mtr", "openingvalue": "-200.00", "openingrate": "2.00/Mtr",
     "closingbalance": "80 Mtr", "closingvalue": "-160.00", "closingrate": "2.00/Mtr", "category": ""},
]
STOCK_VOUCHERS = [
    voucher("g-i1", "Purchase", "P-9", D(9), [entry("Purchases", "700.00", True), entry("Vendor", "700.00", False)], party="Vendor",
            inventory=[stock("Widget", "10", "50", "500.00", True, batch_name="BATCH-101"),
                       stock("Gadget", "5", "40", "200.00", True, godown="Shelf A")]),
    voucher("g-i2", "Sales", "S-9", D(8), [entry("ABC Traders", "750.00", True), entry("Sales Account", "750.00", False)], party="ABC Traders",
            inventory=[stock("Widget", "5", "100", "500.00", False), stock("Cable", "20", "2", "40.00", False, godown="", unit="Mtr")]),
    voucher("g-i3", "Sales", "S-X", D(7), [entry("ABC Traders", "100.00", True), entry("Sales Account", "100.00", False)], cancelled=True,
            inventory=[stock("Widget", "99", "1", "99.00", False)]),
    voucher("g-i4", "Journal", "J-OPT", D(6), [entry("Rent", "1.00", True), entry("Cash", "1.00", False)], optional=True,
            inventory=[stock("Widget", "77", "1", "77.00", False)]),
]


def test_stock_summary_and_valuation_use_tallys_own_figures(server, api, ws_url, org_id):
    ctx = ctx_for(server, api, ws_url, org_id, masters={"stock_item": ITEMS})
    r, bridge = ctx.call("GET", "/inventory/stock-summary", params={"as_on": D(0)})
    assert r.status_code == 200, r.text
    ss = r.json()
    assert [i["name"] for i in ss["items"]] == ["Cable", "Gadget", "Widget"] and dec(ss["total_value"]) == 2160
    assert {x["group"]: (x["items"], dec(x["value"])) for x in ss["groups"]} == {"Hardware": (2, 2000), "(No group)": (1, 160)}
    assert ss["items"][2]["closing"] == {"quantity": "15", "rate": "100.00", "value": "1500.00"} and ss["items"][2]["unit"] == "Nos"
    assert [c for c in bridge.queries("masters") if c["kind"] == "stock_item"][0]["to"] == D(0)
    assert [i["name"] for i in ctx.call("GET", "/inventory/stock-summary", params={"group": "hardware", "search": "wid"})[0].json()["items"]] == ["Widget"]
    val = ctx.call("GET", "/inventory/valuation")[0].json()
    assert [i["name"] for i in val["items"]] == ["Widget", "Gadget", "Cable"]                       # biggest value first
    assert dec(val["total_closing_value"]) == 2160 and dec(val["total_opening_value"]) == 1200
    widget = val["items"][0]
    assert dec(widget["change"]) == 500 and dec(widget["share_percent"]) == dec("69.44") and dec(widget["closing_rate"]) == 100
    assert sum(dec(i["share_percent"]) for i in val["items"]) in (dec("99.99"), dec("100.00"), dec("100.01"))


def test_stock_movements_skip_cancelled_and_optional_and_total_per_unit(server, api, ws_url, org_id):
    ctx = ctx_for(server, api, ws_url, org_id, vouchers=STOCK_VOUCHERS)
    r, bridge = ctx.call("GET", "/inventory/stock-movements", params={"from": D(30)})
    assert r.status_code == 200, r.text
    m = r.json()
    assert [(l["voucher_number"], l["stock_item"], l["direction"], l["quantity"]) for l in m["items"]] == [
        ("P-9", "Widget", "in", "10"), ("P-9", "Gadget", "in", "5"), ("S-9", "Widget", "out", "5"), ("S-9", "Cable", "out", "20")]
    totals = {t["unit"]: t for t in m["totals_by_unit"]}
    assert dec(totals["Nos"]["in_quantity"]) == 15 and dec(totals["Nos"]["out_quantity"]) == 5 and dec(totals["Nos"]["in_value"]) == 700 and dec(totals["Nos"]["out_value"]) == 500
    assert dec(totals["Mtr"]["out_quantity"]) == 20 and len(totals) == 2                             # Nos and Mtr never added together
    assert next(l for l in m["items"] if l["stock_item"] == "Cable")["godown"] == "(No godown)"
    assert next(l for l in m["items"] if l["stock_item"] == "Widget")["batch_name"] == "BATCH-101"
    only = ctx.call("GET", "/inventory/stock-movements", params={"from": D(30), "item": "widget"})[0].json()
    assert [l["voucher_number"] for l in only["items"]] == ["P-9", "S-9"] and bridge.queries("vouchers")[0]["include_entries"] is True
    assert [l["stock_item"] for l in ctx.call("GET", "/inventory/stock-movements", params={"from": D(30), "direction": "in"})[0].json()["items"]] == ["Widget", "Gadget"]
    assert [l["stock_item"] for l in ctx.call("GET", "/inventory/stock-movements", params={"from": D(30), "godown": "shelf a"})[0].json()["items"]] == ["Gadget"]
    paged = ctx.call("GET", "/inventory/stock-movements", params={"from": D(30), "limit": 1, "offset": 3})[0].json()
    assert paged["total"] == 4 and [l["stock_item"] for l in paged["items"]] == ["Cable"]
    assert ctx.call("GET", "/inventory/stock-movements", params={"direction": "sideways"})[0].status_code == 422


def test_godown_management_totals_per_godown(server, api, ws_url, org_id):
    ctx = ctx_for(server, api, ws_url, org_id, vouchers=STOCK_VOUCHERS,
                  masters={"godown": [{"name": "Main Location", "parent": ""}, {"name": "Shelf A", "parent": "Main Location"}, {"name": "Empty", "parent": ""}]})
    r, _ = ctx.call("GET", "/inventory/godowns", params={"from": D(30)})
    assert r.status_code == 200, r.text
    by = {x["name"]: x for x in r.json()["godowns"]}
    assert dec(by["Main Location"]["in_value"]) == 500 and dec(by["Main Location"]["out_value"]) == 500 and by["Main Location"]["items_moved"] == 1
    assert dec(by["Shelf A"]["in_value"]) == 200 and by["Shelf A"]["parent"] == "Main Location"
    assert by["Empty"]["items_moved"] == 0 and by["Empty"]["totals_by_unit"] == []
    assert dec(by["(No godown)"]["out_value"]) == 40                                                  # stock moved outside any godown master is still shown


def test_stock_report_reconciles_opening_plus_flow_to_closing(server, api, ws_url, org_id):
    # Widget: 10 + 10 in - 5 out = 15 (matches Tally's closing). Gadget: 0 + 5 = 5. Cable: 100 - 20 = 80.
    r, _ = ctx_for(server, api, ws_url, org_id, vouchers=STOCK_VOUCHERS, masters={"stock_item": ITEMS}).call("GET", "/reports/stock", params={"from": D(30)})
    assert r.status_code == 200, r.text
    rep = r.json()
    lines = {l["name"]: l for grp in rep["groups"] for l in grp["items"]}
    assert all(l["reconciles"] is True for l in lines.values()), lines
    assert dec(lines["Widget"]["inward_quantity"]) == 10 and dec(lines["Widget"]["outward_quantity"]) == 5 and dec(rep["total_closing_value"]) == 2160
    bad = [{**ITEMS[0], "closingbalance": "99 Nos"}, *ITEMS[1:]]
    rep = ctx_for(server, api, ws_url, org_id, vouchers=STOCK_VOUCHERS, masters={"stock_item": bad}).call("GET", "/reports/stock", params={"from": D(30)})[0].json()
    assert {l["name"]: l["reconciles"] for grp in rep["groups"] for l in grp["items"]}["Widget"] is False
    mixed = [{**ITEMS[2], "baseunits": "Box", "openingbalance": "100 Box", "closingbalance": "80 Box"}]   # voucher says Mtr, master says Box
    rep = ctx_for(server, api, ws_url, org_id, vouchers=STOCK_VOUCHERS, masters={"stock_item": mixed}).call("GET", "/reports/stock", params={"from": D(30)})[0].json()
    assert rep["groups"][0]["items"][0]["reconciles"] is None


def test_reports_refuse_bad_input_and_respect_period_order(server, api, ws_url, org_id):
    ctx = ctx_for(server, api, ws_url, org_id)
    for path in ("/reports/trial-balance", "/reports/profit-loss", "/reports/cash-book", "/inventory/godowns"):
        assert ctx.call("GET", path, params={"from": "2026-05-01", "to": "2026-04-01"})[0].status_code == 422, path
    assert ctx.call("GET", "/reports/trial-balance", params={"from": "31-12-2026"})[0].status_code == 422
