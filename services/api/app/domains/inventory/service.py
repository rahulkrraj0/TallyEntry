from collections import defaultdict
from datetime import date
from decimal import Decimal

from fastapi import HTTPException, status

from app.core.dependencies import CompanyContext
from app.domains.inventory import schemas as s
from app.domains.masters.catalog import service as catalog
from app.domains.masters.catalog.schemas import StockItemOut
from app.domains.shared.reads import fetch_all_vouchers, fetch_masters
from app.domains.vouchers.service import _date, optional_period

ZERO = Decimal("0")
NO_GODOWN = "(No godown)"


async def stock_items(ctx: CompanyContext, end: date | None) -> list[StockItemOut]:
    """Stock items with Tally's own opening / closing quantity, rate and value (evaluated up to `end` when given)."""
    return catalog._stock_item(await fetch_masters(ctx, "stock_item", end=end))


def _matches(item: StockItemOut, search: str | None, group: str | None) -> bool:
    if search and search.strip().lower() not in item.name.lower():
        return False
    return group is None or item.parent.lower() == group.strip().lower()


async def stock_summary(ctx, *, search, group, as_on: date | None, limit: int, offset: int) -> s.StockSummaryOut:
    items = [i for i in await stock_items(ctx, as_on) if _matches(i, search, group)]
    items.sort(key=lambda i: i.name.lower())
    per_group: dict[str, list[Decimal]] = defaultdict(list)
    for i in items:
        per_group[i.parent].append(i.closing.value)
    return s.StockSummaryOut(
        as_on=as_on,
        items=[s.StockLine(name=i.name, group=i.parent, unit=i.unit, closing=i.closing) for i in items[offset : offset + limit]],
        groups=[s.StockGroupTotal(group=g or "(No group)", items=len(v), value=sum(v, ZERO)) for g, v in sorted(per_group.items(), key=lambda kv: kv[0].lower())],
        total_value=sum((i.closing.value for i in items), ZERO),
        total=len(items), limit=limit, offset=offset,
    )


async def valuation(ctx, *, search, group, as_on: date | None, limit: int, offset: int) -> s.ValuationOut:
    items = [i for i in await stock_items(ctx, as_on) if _matches(i, search, group)]
    items.sort(key=lambda i: i.closing.value, reverse=True)
    total_closing = sum((i.closing.value for i in items), ZERO)
    lines = [
        s.ValuationLine(
            name=i.name, group=i.parent, unit=i.unit, opening_value=i.opening.value, closing_quantity=i.closing.quantity,
            closing_rate=i.closing.rate, closing_value=i.closing.value, change=i.closing.value - i.opening.value,
            share_percent=(i.closing.value * 100 / total_closing).quantize(Decimal("0.01")) if total_closing else ZERO,
        )
        for i in items
    ]
    return s.ValuationOut(
        as_on=as_on, basis="Tally's own closing value per item (its configured valuation method)", items=lines[offset : offset + limit],
        total_opening_value=sum((i.opening.value for i in items), ZERO), total_closing_value=total_closing,
        total=len(lines), limit=limit, offset=offset,
    )


async def movement_lines(
    ctx: CompanyContext, start: date | None, end: date | None, *, item: str | None = None, godown: str | None = None, direction: str | None = None
) -> list[s.MovementLine]:
    """Stock lines of live vouchers in the period. Cancelled and optional vouchers do not move stock, so they are left out."""
    vouchers = await fetch_all_vouchers(ctx, start=start, end=end, stock_item=item, include_entries=True)
    wanted_item = item.strip().lower() if item else None
    wanted_godown = godown.strip().lower() if godown else None
    lines: list[s.MovementLine] = []
    for v in vouchers:
        if v["cancelled"] or v["optional"]:
            continue
        for i in v["inventory"]:
            if wanted_item and i["stock_item"].lower() != wanted_item:
                continue
            place = i["godown"] or NO_GODOWN
            if wanted_godown and place.lower() != wanted_godown:
                continue
            dirn = "in" if i["is_inward"] else "out"
            if direction and dirn != direction:
                continue
            lines.append(
                s.MovementLine(
                    date=_date(v["date"]), voucher_guid=v["guid"], voucher_type=v["voucher_type"], voucher_number=v["number"], party=v["party"],
                    stock_item=i["stock_item"], godown=place, batch_name=i.get("batch_name", ""), unit=i["unit"], direction=dirn,
                    quantity=Decimal(i["quantity"]), rate=Decimal(i["rate"]), amount=Decimal(i["amount"]),
                )
            )
    lines.sort(key=lambda l: (l.date or date.min, l.voucher_number or ""), reverse=True)
    return lines


def unit_totals(lines: list[s.MovementLine]) -> list[s.UnitTotals]:
    """Quantities of different units are never added together, so totals are kept per unit."""
    acc: dict[str, dict[str, Decimal]] = defaultdict(lambda: defaultdict(lambda: ZERO))
    for l in lines:
        a = acc[l.unit]
        a[f"{l.direction}_quantity"] += l.quantity
        a[f"{l.direction}_value"] += l.amount
    return [
        s.UnitTotals(unit=u, in_quantity=a["in_quantity"], in_value=a["in_value"], out_quantity=a["out_quantity"], out_value=a["out_value"])
        for u, a in sorted(acc.items())
    ]


async def movements(ctx, *, start, end, item, godown, direction, limit: int, offset: int) -> s.MovementsOut:
    start, end = optional_period(start, end)
    if direction not in (None, "in", "out"):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "direction must be 'in' or 'out'")
    lines = await movement_lines(ctx, start, end, item=item, godown=godown, direction=direction)
    return s.MovementsOut(
        from_date=start, to_date=end, items=lines[offset : offset + limit], totals_by_unit=unit_totals(lines),
        total=len(lines), limit=limit, offset=offset,
    )


async def godowns(ctx, *, start, end) -> s.GodownsOut:
    start, end = optional_period(start, end)
    masters = await fetch_masters(ctx, "godown")
    lines = await movement_lines(ctx, start, end)
    by_godown: dict[str, list[s.MovementLine]] = defaultdict(list)
    for l in lines:
        by_godown[l.godown.lower()].append(l)
    out, seen = [], set()
    for g in sorted(masters, key=lambda r: r["name"].lower()):
        seen.add(g["name"].lower())
        out.append(_godown_line(g["name"], g.get("parent", ""), by_godown.get(g["name"].lower(), [])))
    for key, rows in sorted(by_godown.items()):       # stock moved in a place that is not (or no longer) a godown master
        if key not in seen:
            out.append(_godown_line(rows[0].godown, "", rows))
    return s.GodownsOut(
        from_date=start, to_date=end,
        basis="Stock movement totals for the period, per godown. Closing stock per godown is not read from Tally.", godowns=out,
    )


def _godown_line(name: str, parent: str, rows: list[s.MovementLine]) -> s.GodownLine:
    return s.GodownLine(
        name=name, parent=parent, items_moved=len({r.stock_item.lower() for r in rows}),
        in_value=sum((r.amount for r in rows if r.direction == "in"), ZERO),
        out_value=sum((r.amount for r in rows if r.direction == "out"), ZERO),
        totals_by_unit=unit_totals(rows),
    )
