"""Accounting reports, computed from what Tally itself reports: ledger balances (opening / closing for a period), the group
hierarchy, voucher lines, and stock item valuations. Nothing is estimated; where an assumption about Tally is involved the
report either says so in `notes` or carries a reconciliation flag that exposes a mismatch instead of hiding it.

Sign conventions: Tally exports debit balances as NEGATIVE. Internally `dr` means debit-positive; every number shown to a
client is either a Balance (amount + Dr/Cr) or a natural-side amount (income, liabilities... positive on their own side).
"""

import asyncio
import time
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

from fastapi import HTTPException, status

from app.core.dependencies import CompanyContext
from app.domains.inventory.service import stock_items
from app.domains.reports import schemas as s
from app.domains.shared.group_tree import GroupTree
from app.domains.shared.reads import fetch_all_vouchers, fetch_masters
from app.domains.shared.tally_values import ZERO, Balance, balance_from_dr_positive, balance_from_tally, parse_amount
from app.domains.vouchers.service import _date, family_type_names, list_vouchers, resolve_period, to_summary

PERIOD_NOTE = (
    "Balances are evaluated by Tally for the requested period. When no dates are given Tally uses its current period."
)
NO_BILLS_NOTE = "Outstanding is the ledger's closing balance. Bill-wise ageing is not read from Tally."
_ORDER = [
    "capital account", "loans (liability)", "current liabilities", "branch / divisions", "suspense a/c", "fixed assets", "investments",
    "current assets", "misc. expenses (asset)", "sales accounts", "direct incomes", "income (direct)", "purchase accounts", "direct expenses",
    "expenses (direct)", "indirect incomes", "income (indirect)", "indirect expenses", "expenses (indirect)",
]


def _rank(group: str) -> tuple[int, str]:
    key = group.lower()
    return (_ORDER.index(key) if key in _ORDER else len(_ORDER), key)


@dataclass(frozen=True)
class Position:
    name: str
    group: str
    primary: str
    nature: str
    direct: bool
    opening: Decimal        # tally-signed (debit negative)
    closing: Decimal        # tally-signed
    has_closing: bool


async def _ledger_snapshots(
    ctx: CompanyContext, start: date | None, end: date | None
) -> tuple[list[dict[str, str]], dict[str, Decimal] | None]:
    """Fetch ledger closing balances without sending SVFROMDATE, which hangs TallyPrime 7.2.

    When `start` is given, period opening balances are read as closing balances on `start - 1 day`.
    """
    closing_rows = await fetch_masters(ctx, "ledger", end=end)
    if start is None:
        return closing_rows, None
    opening_rows = await fetch_masters(ctx, "ledger", end=start - timedelta(days=1))
    opening_by_name = {
        row["name"].casefold(): parse_amount(row.get("closingbalance"))
        for row in opening_rows
        if row.get("name")
    }
    return closing_rows, opening_by_name


async def positions(ctx: CompanyContext, start: date | None, end: date | None) -> tuple[list[Position], GroupTree]:
    ledgers, opening_by_name = await _ledger_snapshots(ctx, start, end)
    tree = GroupTree(await fetch_masters(ctx, "group"))
    out = [
        Position(
            name=r["name"], group=r.get("parent", ""), primary=tree.primary(r.get("parent", "")), nature=tree.nature(r.get("parent", "")),
            direct=tree.is_direct(r.get("parent", "")),
            opening=opening_by_name.get(r["name"].casefold(), ZERO) if opening_by_name is not None else parse_amount(r.get("openingbalance")),
            closing=parse_amount(r.get("closingbalance")), has_closing=bool((r.get("closingbalance") or "").strip()),
        )
        for r in ledgers
    ]
    return out, tree


def _check_period(start: date | None, end: date | None) -> None:
    if start and end and start > end:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "'from' must not be after 'to'")


def _sum(values) -> Decimal:
    return sum(values, ZERO)


# ------------------------------------------------------------------ trial balance

async def trial_balance(ctx, *, start, end, hide_zero: bool) -> s.TrialBalanceOut:
    _check_period(start, end)
    pos, _ = await positions(ctx, start, end)
    by_primary: dict[str, list[Position]] = defaultdict(list)
    for p in pos:
        if hide_zero and p.opening == 0 and p.closing == 0:
            continue
        by_primary[p.primary or "(No group)"].append(p)
    groups = []
    for primary in sorted(by_primary, key=_rank):
        rows = sorted(by_primary[primary], key=lambda p: p.name.lower())
        groups.append(
            s.TrialGroup(
                group=primary, nature=rows[0].nature,  # type: ignore[arg-type]
                ledgers=[s.TrialLedger(name=p.name, group=p.group, opening=balance_from_tally(p.opening), closing=balance_from_tally(p.closing)) for p in rows],
                closing=balance_from_tally(_sum(p.closing for p in rows)),
            )
        )
    all_rows = [p for rows in by_primary.values() for p in rows]
    debit = _sum(-p.closing for p in all_rows if p.closing < 0)
    credit = _sum(p.closing for p in all_rows if p.closing > 0)
    return s.TrialBalanceOut(
        period=s.Period(from_date=start, to_date=end), groups=groups, total_debit=debit, total_credit=credit,
        difference=debit - credit, balanced=debit == credit,
        notes=[PERIOD_NOTE, "A difference usually means opening stock was entered without a matching ledger (Tally's 'difference in opening balances')."],
    )


# ------------------------------------------------------------------ profit & loss, balance sheet

def _group_lines(rows: list[tuple[str, str, Decimal]], hide_zero: bool = True) -> list[s.GroupLine]:
    """rows: (primary group, ledger name, natural amount)."""
    acc: dict[str, list[s.AmountLine]] = defaultdict(list)
    for primary, name, amount in rows:
        if hide_zero and amount == 0:
            continue
        acc[primary].append(s.AmountLine(name=name, amount=amount))
    return [
        s.GroupLine(group=g, amount=_sum(l.amount for l in lines), ledgers=sorted(lines, key=lambda l: l.name.lower()))
        for g, lines in sorted(acc.items(), key=lambda kv: _rank(kv[0]))
    ]


def _income_expense(pos: list[Position], *, cumulative: bool):
    """Natural-side amounts: income is credit-positive, expense debit-positive. Period movement = closing - opening;
    `cumulative` (balance sheet) uses the closing balance alone, i.e. the year to date."""
    def move(p: Position) -> Decimal:       # tally-signed movement
        return p.closing if cumulative else p.closing - p.opening
    di, de, ii, ie = [], [], [], []
    for p in pos:
        if p.nature == "income":
            (di if p.direct else ii).append((p.primary, p.name, move(p)))
        elif p.nature == "expense":
            (de if p.direct else ie).append((p.primary, p.name, -move(p)))
    return di, de, ii, ie


async def _stock_totals(ctx, end: date | None) -> tuple[Decimal, Decimal]:
    items = await stock_items(ctx, end)
    return _sum(i.opening.value for i in items), _sum(i.closing.value for i in items)


async def profit_loss(ctx, *, start, end, hide_zero: bool) -> s.ProfitLossOut:
    _check_period(start, end)
    pos, _ = await positions(ctx, start, end)
    opening_stock, closing_stock = await _stock_totals(ctx, end)
    di, de, ii, ie = (_group_lines(r, hide_zero) for r in _income_expense(pos, cumulative=False))
    t_di, t_de = _sum(g.amount for g in di), _sum(g.amount for g in de)
    t_ii, t_ie = _sum(g.amount for g in ii), _sum(g.amount for g in ie)
    gross = (t_di + closing_stock) - (t_de + opening_stock)
    return s.ProfitLossOut(
        period=s.Period(from_date=start, to_date=end), opening_stock=opening_stock, closing_stock=closing_stock,
        direct_income=di, direct_expense=de, indirect_income=ii, indirect_expense=ie,
        total_direct_income=t_di, total_direct_expense=t_de, gross_profit=gross,
        total_indirect_income=t_ii, total_indirect_expense=t_ie, net_profit=gross + t_ii - t_ie,
        notes=[
            PERIOD_NOTE,
            "Amounts are on their natural side (income = credit, expense = debit). Negative net/gross profit is a loss.",
            "Opening and closing stock are the sums of Tally's stock item values; ledgers under stock groups are not double counted.",
        ],
    )


async def balance_sheet(ctx, *, end: date | None, hide_zero: bool) -> s.BalanceSheetOut:
    pos, _ = await positions(ctx, None, end)
    opening_stock, closing_stock = await _stock_totals(ctx, end)
    di, de, ii, ie = _income_expense(pos, cumulative=True)
    net_profit = _sum(a for *_, a in di) + _sum(a for *_, a in ii) - _sum(a for *_, a in de) - _sum(a for *_, a in ie) + closing_stock - opening_stock
    liabilities = _group_lines([(p.primary, p.name, p.closing) for p in pos if p.nature == "liability"], hide_zero)
    assets = _group_lines([(p.primary, p.name, -p.closing) for p in pos if p.nature == "asset"], hide_zero)
    unclassified = _group_lines([(p.primary or "(No group)", p.name, -p.closing) for p in pos if p.nature == "unknown"], hide_zero)
    if closing_stock:
        assets.append(s.GroupLine(group="Closing Stock", amount=closing_stock, ledgers=[]))
    if net_profit:
        liabilities.append(s.GroupLine(group="Profit & Loss A/c (current period)", amount=net_profit, ledgers=[]))
    total_l, total_a = _sum(g.amount for g in liabilities), _sum(g.amount for g in assets)
    return s.BalanceSheetOut(
        period=s.Period(to_date=end), liabilities=liabilities, assets=assets, unclassified=unclassified, net_profit=net_profit,
        total_liabilities=total_l, total_assets=total_a, difference=total_a - total_l, balanced=total_a == total_l and not unclassified,
        notes=[
            PERIOD_NOTE,
            "Liabilities are credit-positive and assets debit-positive; a negative figure is a balance on the opposite side.",
            "Net profit is year-to-date including the stock adjustment. A non-zero difference or any unclassified group needs checking in Tally.",
        ],
    )


# ------------------------------------------------------------------ ledger statements

def _counter_ledgers(entries: list[dict], ledger: str) -> str:
    others: dict[str, Decimal] = defaultdict(lambda: ZERO)
    for e in entries:
        if e["ledger"].lower() != ledger.lower():
            others[e["ledger"]] += Decimal(e["amount"])
    return ", ".join(name for name, _ in sorted(others.items(), key=lambda kv: (-kv[1], kv[0].lower())))


def build_statement(
    ledger: str, group: str, opening_tally: Decimal, closing_tally: Decimal | None, vouchers: list[dict], period: s.Period
) -> s.StatementOut:
    running = -opening_tally                      # debit-positive
    lines, total_dr, total_cr = [], ZERO, ZERO
    for v in vouchers:
        if v["cancelled"] or v["optional"]:       # neither affects any balance
            continue
        mine = [e for e in v["entries"] if e["ledger"].lower() == ledger.lower()]
        dr = _sum(Decimal(e["amount"]) for e in mine if e["is_debit"])
        cr = _sum(Decimal(e["amount"]) for e in mine if not e["is_debit"])
        if dr == 0 and cr == 0:
            continue
        running += dr - cr
        total_dr, total_cr = total_dr + dr, total_cr + cr
        lines.append(
            s.StatementLine(
                date=_date(v["date"]), voucher_guid=v["guid"], voucher_type=v["voucher_type"], voucher_number=v["number"],
                particulars=_counter_ledgers(v["entries"], ledger), narration=v["narration"], debit=dr, credit=cr,
                balance=balance_from_dr_positive(running),
            )
        )
    tally_closing = balance_from_tally(closing_tally) if closing_tally is not None else None
    return s.StatementOut(
        ledger=ledger, group=group, period=period, opening=balance_from_tally(opening_tally), lines=lines,
        total_debit=total_dr, total_credit=total_cr, closing=balance_from_dr_positive(running), tally_closing=tally_closing,
        reconciles=None if closing_tally is None else (running == -closing_tally),
    )


async def ledger_report(ctx, *, ledger: str, start, end, limit: int = 100, offset: int = 0):
    """Ledger Report reuses the All Vouchers read and pagination flow."""
    if start is not None and end is not None and start > end:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "'from' must not be after 'to'")
    return await list_vouchers(
        ctx,
        ledger=ledger,
        start=start,
        end=end,
        include_entries=False,
        limit=limit,
        offset=offset,
    )


async def ledger_statement(ctx, *, ledger: str, start, end) -> s.StatementOut:
    """Build the complete opening-to-closing statement used by ledger CSV exports."""
    start, end = resolve_period(start, end)
    rows, opening_by_name = await _ledger_snapshots(ctx, start, end)
    match = next((row for row in rows if row.get("name", "").casefold() == ledger.strip().casefold()), None)
    if match is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"Ledger '{ledger}' was not found in Tally.")

    vouchers = await fetch_all_vouchers(
        ctx,
        start=start,
        end=end,
        ledger=match["name"],
        include_entries=True,
        ledger_statement=True,
    )
    period = s.Period(from_date=start, to_date=end)
    opening = opening_by_name.get(match["name"].casefold(), ZERO) if opening_by_name is not None else parse_amount(match.get("openingbalance"))
    closing = parse_amount(match.get("closingbalance")) if (match.get("closingbalance") or "").strip() else None
    return build_statement(
        match["name"],
        match.get("parent", ""),
        opening,
        closing,
        vouchers,
        period,
    )


async def books(ctx, *, groups: list[str], start, end) -> s.BooksOut:
    """Build cash/bank books from ledger-filtered reads to keep Tally exports small."""
    start, end = resolve_period(start, end)
    rows, opening_by_name = await _ledger_snapshots(ctx, start, end)
    tree = GroupTree(await fetch_masters(ctx, "group"))
    chosen = [r for r in rows if any(tree.is_under(r.get("parent", ""), g) for g in groups)]
    period = s.Period(from_date=start, to_date=end)
    if not chosen:
        return s.BooksOut(period=period, books=[])
    out = []
    for r in sorted(chosen, key=lambda r: r["name"].lower()):
        vouchers = await fetch_all_vouchers(
            ctx,
            start=start,
            end=end,
            ledger=r["name"],
            include_entries=True,
            ledger_statement=True,
        )
        opening = opening_by_name.get(r["name"].casefold(), ZERO) if opening_by_name is not None else parse_amount(r.get("openingbalance"))
        closing = parse_amount(r.get("closingbalance")) if (r.get("closingbalance") or "").strip() else None
        out.append(build_statement(r["name"], r.get("parent", ""), opening, closing, vouchers, period))
    return s.BooksOut(period=period, books=out)


# ------------------------------------------------------------------ receivables / payables

async def outstanding(ctx, *, kind: str, end: date | None, hide_zero: bool) -> s.OutstandingOut:
    group = "Sundry Debtors" if kind == "receivable" else "Sundry Creditors"
    rows = await fetch_masters(ctx, "ledger", end=end)
    tree = GroupTree(await fetch_masters(ctx, "group"))
    parties = []
    for r in rows:
        if not tree.is_under(r.get("parent", ""), group):
            continue
        closing = parse_amount(r.get("closingbalance"))
        due = -closing if kind == "receivable" else closing       # positive = the party owes us / we owe the party
        if hide_zero and due == 0:
            continue
        parties.append(s.PartyLine(name=r["name"], group=r.get("parent", ""), outstanding=balance_from_tally(closing), due=due))
    parties.sort(key=lambda p: (-p.due, p.name.lower()))
    total_due = _sum(p.due for p in parties if p.due > 0)
    total_adv = _sum(-p.due for p in parties if p.due < 0)
    return s.OutstandingOut(
        kind=kind, as_on=end, parties=parties, total_due=total_due, total_advance=total_adv, net_due=total_due - total_adv,
        notes=[NO_BILLS_NOTE, "A negative 'due' is an advance / opposite balance for that party."],
    )


# ------------------------------------------------------------------ registers / daybook

def _is_live(v: dict) -> bool:
    return not v["cancelled"]


async def register(ctx, *, family: str, start, end, limit: int, offset: int) -> s.RegisterOut:
    from app.domains.vouchers.service import FAMILIES

    start, end = resolve_period(start, end)
    names = await family_type_names(ctx, FAMILIES[family])
    vouchers = await fetch_all_vouchers(ctx, start=start, end=end, types=names, include_entries=False)
    live = [v for v in vouchers if _is_live(v)]
    months: dict[str, list[Decimal]] = defaultdict(list)
    for v in live:
        months[v["date"][:7]].append(Decimal(v["amount"]))
    return s.RegisterOut(
        kind=family, from_date=start, to_date=end, items=[to_summary(v, detail=False) for v in vouchers[offset : offset + limit]],  # type: ignore[misc]
        monthly=[s.MonthTotal(month=m, count=len(a), amount=_sum(a)) for m, a in sorted(months.items())],
        total_amount=_sum(Decimal(v["amount"]) for v in live), cancelled_count=len(vouchers) - len(live),
        total=len(vouchers), limit=limit, offset=offset,
    )


async def daybook(ctx, *, day: date | None, start, end, limit: int, offset: int) -> s.DaybookOut:
    if day:
        start = end = day
    elif start is None and end is None:
        start = end = date.today()
    start, end = resolve_period(start, end) if start is None or end is None else (start, end)
    if start > end:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "'from' must not be after 'to'")
    vouchers = await fetch_all_vouchers(ctx, start=start, end=end, include_entries=False)
    live = [v for v in vouchers if _is_live(v)]
    types: dict[str, list[Decimal]] = defaultdict(list)
    for v in live:
        types[v["voucher_type"]].append(Decimal(v["amount"]))
    return s.DaybookOut(
        from_date=start, to_date=end, items=[to_summary(v, detail=False) for v in vouchers[offset : offset + limit]],  # type: ignore[misc]
        totals_by_type=[s.TypeTotal(voucher_type=t, count=len(a), amount=_sum(a)) for t, a in sorted(types.items(), key=lambda kv: kv[0].lower())],
        total_amount=_sum(Decimal(v["amount"]) for v in live), cancelled_count=len(vouchers) - len(live),
        total=len(vouchers), limit=limit, offset=offset,
    )


# ------------------------------------------------------------------ stock report

async def stock_report(ctx, *, start, end) -> s.StockReportOut:
    from app.domains.inventory.service import movement_lines

    start, end = resolve_period(start, end)
    items = await stock_items(ctx, end)
    moves = await movement_lines(ctx, start, end)
    flow: dict[str, dict[str, Decimal]] = defaultdict(lambda: {"in": ZERO, "out": ZERO})
    units: dict[str, set[str]] = defaultdict(set)
    for m in moves:
        flow[m.stock_item.lower()][m.direction] += m.quantity
        units[m.stock_item.lower()].add(m.unit)
    grouped: dict[str, list[s.StockReportLine]] = defaultdict(list)
    for i in items:
        f = flow.get(i.name.lower(), {"in": ZERO, "out": ZERO})
        same_unit = units.get(i.name.lower(), set()) <= {i.unit}
        grouped[i.parent].append(
            s.StockReportLine(
                name=i.name, unit=i.unit, opening_quantity=i.opening.quantity, inward_quantity=f["in"], outward_quantity=f["out"],
                closing_quantity=i.closing.quantity, closing_value=i.closing.value,
                reconciles=(i.opening.quantity + f["in"] - f["out"] == i.closing.quantity) if same_unit else None,
            )
        )
    groups = [
        s.StockReportGroup(group=g or "(No group)", items=sorted(rows, key=lambda r: r.name.lower()), closing_value=_sum(r.closing_value for r in rows))
        for g, rows in sorted(grouped.items(), key=lambda kv: kv[0].lower())
    ]
    return s.StockReportOut(
        from_date=start, to_date=end, groups=groups, total_closing_value=_sum(g.closing_value for g in groups),
        notes=["'reconciles' checks opening + inward - outward = closing from voucher stock lines; it is null when units differ.",
               "Opening quantity is Tally's opening for the period only if Tally evaluates items for the period start."],
    )


# ------------------------------------------------------------------ lightweight dashboard summary

_DASHBOARD_CACHE_TTL_SECONDS = 60.0
_DASHBOARD_REFRESH_COOLDOWN_SECONDS = 10.0
_dashboard_cache: dict[str, tuple[float, s.DashboardSummaryOut]] = {}
_dashboard_locks: dict[str, asyncio.Lock] = {}


def _dashboard_lock(company_key: str) -> asyncio.Lock:
    lock = _dashboard_locks.get(company_key)
    if lock is None:
        lock = asyncio.Lock()
        _dashboard_locks[company_key] = lock
    return lock


def _compute_outstanding(rows: list[dict[str, str]], tree: GroupTree, *, group: str, kind: str) -> s.DashboardOutstandingSummary:
    total_due = ZERO
    total_adv = ZERO
    party_count = 0
    for r in rows:
        if not tree.is_under(r.get("parent", ""), group):
            continue
        closing = parse_amount(r.get("closingbalance"))
        due = -closing if kind == "receivable" else closing
        if due == 0:
            continue
        party_count += 1
        if due > 0:
            total_due += due
        else:
            total_adv += -due
    return s.DashboardOutstandingSummary(
        total_due=total_due,
        total_advance=total_adv,
        net_due=total_due - total_adv,
        party_count=party_count,
    )


def _compute_group_balance(rows: list[dict[str, str]], tree: GroupTree, *, groups: tuple[str, ...]) -> s.DashboardBalanceSummary:
    total_tally = ZERO
    count = 0
    for r in rows:
        if not any(tree.is_under(r.get("parent", ""), g) for g in groups):
            continue
        total_tally += parse_amount(r.get("closingbalance"))
        count += 1
    return s.DashboardBalanceSummary(balance=balance_from_tally(total_tally), ledger_count=count)


def _summarize_vouchers(vouchers: list[dict]) -> s.DashboardRegisterSummary:
    live = [v for v in vouchers if _is_live(v)]
    return s.DashboardRegisterSummary(
        total_amount=_sum(Decimal(v["amount"]) for v in live),
        live_count=len(live),
        cancelled_count=len(vouchers) - len(live),
    )


def _is_busy_or_cooldown(exc: HTTPException) -> bool:
    detail = str(exc.detail).lower()
    return exc.status_code in (503, 504) or "busy" in detail or "cooling down" in detail or "timed out" in detail


async def dashboard_summary(ctx: CompanyContext, *, refresh: bool = False) -> s.DashboardSummaryOut:
    """Fetch all 6 dashboard figures sequentially in 4 lightweight Tally reads, cached briefly per company."""
    company_key = str(ctx.company.id)
    now = time.monotonic()
    ttl = _DASHBOARD_REFRESH_COOLDOWN_SECONDS if refresh else _DASHBOARD_CACHE_TTL_SECONDS

    cached_entry = _dashboard_cache.get(company_key)
    if cached_entry and (now - cached_entry[0]) < ttl:
        return cached_entry[1].model_copy(update={"cached": True})

    async with _dashboard_lock(company_key):
        now = time.monotonic()
        cached_entry = _dashboard_cache.get(company_key)
        if cached_entry and (now - cached_entry[0]) < ttl:
            return cached_entry[1].model_copy(update={"cached": True})

        start, end = resolve_period(None, None)

        # 1. Groups (once)
        group_rows = await fetch_masters(ctx, "group")
        tree = GroupTree(group_rows)

        # 2. Ledgers (once) — feeds Receivables, Payables, Cash & Bank with zero cash/bank voucher scans
        ledger_rows = await fetch_masters(ctx, "ledger")
        receivables = _compute_outstanding(ledger_rows, tree, group="Sundry Debtors", kind="receivable")
        payables = _compute_outstanding(ledger_rows, tree, group="Sundry Creditors", kind="payable")
        cash = _compute_group_balance(ledger_rows, tree, groups=("Cash-in-Hand",))
        bank = _compute_group_balance(ledger_rows, tree, groups=("Bank Accounts", "Bank OD A/c"))

        # 3. Voucher types (once) — reused for both Sales & Purchases
        vtype_rows = await fetch_masters(ctx, "voucher_type")
        vtype_tree = GroupTree(vtype_rows)
        sales_types = {"sales"}
        sales_types.update(r["name"].lower() for r in vtype_rows if vtype_tree.primary(r["name"]).lower() == "sales")
        purchase_types = {"purchase"}
        purchase_types.update(r["name"].lower() for r in vtype_rows if vtype_tree.primary(r["name"]).lower() == "purchase")
        combined_names = sorted(
            {"Sales", "Purchase"}
            | {r["name"] for r in vtype_rows if vtype_tree.primary(r["name"]).lower() in ("sales", "purchase")},
            key=str.lower,
        )

        # 4. One compact summary voucher read for Sales + Purchases (no entries/lines)
        sales_summary: s.DashboardRegisterSummary | None = None
        purchase_summary: s.DashboardRegisterSummary | None = None
        vouchers_error: str | None = None
        try:
            vouchers = await fetch_all_vouchers(ctx, start=start, end=end, types=combined_names, include_entries=False)
            sales_v = [v for v in vouchers if v.get("voucher_type", "").lower() in sales_types]
            purchase_v = [v for v in vouchers if v.get("voucher_type", "").lower() in purchase_types]
            sales_summary = _summarize_vouchers(sales_v)
            purchase_summary = _summarize_vouchers(purchase_v)
        except HTTPException as exc:
            if _is_busy_or_cooldown(exc):
                raise
            vouchers_error = str(exc.detail)

        result = s.DashboardSummaryOut(
            from_date=start,
            to_date=end,
            generated_at=datetime.now(timezone.utc).isoformat(),
            cached=False,
            sales=sales_summary,
            purchases=purchase_summary,
            vouchers_error=vouchers_error,
            receivables=receivables,
            payables=payables,
            cash=cash,
            bank=bank,
        )
        _dashboard_cache[company_key] = (time.monotonic(), result)
        return result
