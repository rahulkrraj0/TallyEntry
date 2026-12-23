"""Read access to every Tally master except ledgers (which have their own CRUD domain).

Rows come from the Bridge as plain string fields; this layer turns them into typed models (Decimal money, bools, ints) and
adds the two derived facts other features depend on: a group's nature / primary group, and a voucher type's base type.
"""

from decimal import Decimal, InvalidOperation
from typing import Any, Callable

from fastapi import HTTPException, status

from app.core.dependencies import CompanyContext
from app.domains.jobs.models import SyncJob
from app.domains.jobs.service import run_command_job
from app.domains.masters.catalog import schemas as m
from app.domains.shared.group_tree import GroupTree
from app.domains.shared.reads import fetch_masters
from app.domains.shared.tally_values import parse_amount, parse_bool, parse_int, parse_quantity, parse_rate
from app.websocket.protocol import (
    ACTION_COST_CENTRE_CREATE,
    ACTION_COST_CENTRE_DELETE,
    ACTION_COST_CENTRE_UPDATE,
    ACTION_COST_CATEGORY_CREATE,
    ACTION_COST_CATEGORY_DELETE,
    ACTION_COST_CATEGORY_UPDATE,
    ACTION_GODOWN_CREATE,
    ACTION_GODOWN_DELETE,
    ACTION_GODOWN_UPDATE,
    ACTION_GROUP_CREATE,
    ACTION_GROUP_DELETE,
    ACTION_GROUP_UPDATE,
    ACTION_STOCK_GROUP_CREATE,
    ACTION_STOCK_GROUP_DELETE,
    ACTION_STOCK_GROUP_UPDATE,
    ACTION_STOCK_ITEM_CREATE,
    ACTION_STOCK_ITEM_DELETE,
    ACTION_STOCK_ITEM_UPDATE,
    ACTION_STOCK_CATEGORY_CREATE,
    ACTION_UNIT_CREATE,
    ACTION_UNIT_DELETE,
    ACTION_UNIT_UPDATE,
)


def _group(rows: list[dict[str, str]]) -> list[m.GroupOut]:
    tree = GroupTree(rows)
    return [
        m.GroupOut(
            name=r["name"],
            parent=r.get("parent", ""),
            primary_group=tree.primary(r["name"]),
            nature=tree.nature(r["name"]),
            is_revenue=parse_bool(r.get("isrevenue")),
            affects_gross_profit=tree.is_direct(r["name"]),
            is_reserved=bool(r.get("reservedname", "").strip()),
        )
        for r in rows
    ]


def _stock_item(rows: list[dict[str, str]]) -> list[m.StockItemOut]:
    out = []
    for r in rows:
        open_qty, open_unit = parse_quantity(r.get("openingbalance"))
        close_qty, close_unit = parse_quantity(r.get("closingbalance"))
        out.append(
            m.StockItemOut(
                name=r["name"],
                parent=r.get("parent", ""),
                category=r.get("category", ""),
                product_code=r.get("partno", "") or r.get("mailingname", ""),
                hsn_code=r.get("hsndetails.hsncode", "") or r.get("hsncode", ""),
                unit=r.get("baseunits", "") or close_unit or open_unit,
                opening=m.StockPosition(quantity=open_qty, rate=parse_rate(r.get("openingrate")), value=abs(parse_amount(r.get("openingvalue")))),
                closing=m.StockPosition(quantity=close_qty, rate=parse_rate(r.get("closingrate")), value=abs(parse_amount(r.get("closingvalue")))),
            )
        )
    return out


def _unit(rows: list[dict[str, str]]) -> list[m.UnitOut]:
    out = []
    for r in rows:
        try:
            conversion = Decimal(r["conversion"].strip()) if r.get("conversion", "").strip() else None
        except InvalidOperation:
            conversion = None
        out.append(
            m.UnitOut(
                name=r["name"],
                original_name=r.get("originalname", ""),
                is_simple=parse_bool(r.get("issimpleunit"), default=True),
                base_unit=r.get("baseunits", ""),
                additional_unit=r.get("additionalunits", ""),
                conversion=conversion,
                decimal_places=parse_int(r.get("decimalplaces")),
            )
        )
    return out


def _voucher_type(rows: list[dict[str, str]]) -> list[m.VoucherTypeOut]:
    tree = GroupTree(rows)  # same parent-chain shape as groups: the root of the chain is the base voucher type
    return [
        m.VoucherTypeOut(
            name=r["name"],
            parent=r.get("parent", ""),
            base_type=tree.primary(r["name"]),
            numbering_method=r.get("numberingmethod", ""),
            is_active=parse_bool(r.get("isactive"), default=True),
        )
        for r in rows
    ]


# path segment -> (Bridge master kind, builder, response item model)
CATALOG: dict[str, tuple[str, Callable[[list[dict[str, str]]], list[Any]], type]] = {
    "groups": ("group", _group, m.GroupOut),
    "stock-groups": ("stock_group", lambda rows: [m.StockGroupOut(name=r["name"], parent=r.get("parent", "")) for r in rows], m.StockGroupOut),
    "stock-categories": ("stock_category", lambda rows: [m.StockCategoryOut(name=r["name"]) for r in rows], m.StockCategoryOut),
    "stock-items": ("stock_item", _stock_item, m.StockItemOut),
    "units": ("unit", _unit, m.UnitOut),
    "godowns": ("godown", lambda rows: [m.GodownOut(name=r["name"], parent=r.get("parent", "")) for r in rows], m.GodownOut),
    "cost-centres": ("cost_centre", lambda rows: [m.CostCentreOut(name=r["name"], parent=r.get("parent", ""), category=r.get("category", "")) for r in rows], m.CostCentreOut),
    "cost-categories": (
        "cost_category",
        lambda rows: [
            m.CostCategoryOut(
                name=r["name"],
                allocate_revenue=parse_bool(r.get("allocaterevenue"), default=True),
                allocate_non_revenue=parse_bool(r.get("allocatenonrevenue")),
            )
            for r in rows
        ],
        m.CostCategoryOut,
    ),
    "voucher-types": ("voucher_type", _voucher_type, m.VoucherTypeOut),
}


async def load(ctx: CompanyContext, segment: str) -> list[Any]:
    kind, build, _ = CATALOG[segment]
    return build(await fetch_masters(ctx, kind))


async def list_page(
    ctx: CompanyContext, segment: str, *, search: str | None, parent: str | None, limit: int, offset: int
) -> m.Page[Any]:
    items = await load(ctx, segment)
    if search:
        needle = search.strip().lower()
        items = [i for i in items if needle in i.name.lower()]
    if parent is not None:
        items = [i for i in items if getattr(i, "parent", None) is not None and i.parent.lower() == parent.strip().lower()]
    items.sort(key=lambda i: i.name.lower())
    return m.Page(items=items[offset : offset + limit], total=len(items), limit=limit, offset=offset)


async def get_one(ctx: CompanyContext, segment: str, name: str) -> Any:
    wanted = name.strip().lower()
    for item in await load(ctx, segment):
        if item.name.lower() == wanted:
            return item
    raise HTTPException(status.HTTP_404_NOT_FOUND, f"'{name}' was not found")


SEGMENT_ACTIONS = {
    "groups": (ACTION_GROUP_CREATE, ACTION_GROUP_UPDATE, ACTION_GROUP_DELETE),
    "stock-groups": (ACTION_STOCK_GROUP_CREATE, ACTION_STOCK_GROUP_UPDATE, ACTION_STOCK_GROUP_DELETE),
    "stock-items": (ACTION_STOCK_ITEM_CREATE, ACTION_STOCK_ITEM_UPDATE, ACTION_STOCK_ITEM_DELETE),
    "units": (ACTION_UNIT_CREATE, ACTION_UNIT_UPDATE, ACTION_UNIT_DELETE),
    "godowns": (ACTION_GODOWN_CREATE, ACTION_GODOWN_UPDATE, ACTION_GODOWN_DELETE),
    "cost-centres": (ACTION_COST_CENTRE_CREATE, ACTION_COST_CENTRE_UPDATE, ACTION_COST_CENTRE_DELETE),
    "cost-categories": (ACTION_COST_CATEGORY_CREATE, ACTION_COST_CATEGORY_UPDATE, ACTION_COST_CATEGORY_DELETE),
}
CREATE_ONLY_SEGMENT_ACTIONS = {
    "stock-categories": ACTION_STOCK_CATEGORY_CREATE,
}


def _base(ctx: CompanyContext) -> dict[str, Any]:
    return {"tally_company_guid": ctx.company.tally_guid, "tally_company_name": ctx.company.name}


async def _mutate(ctx: CompanyContext, action: str, payload: dict[str, Any], segment: str | None = None) -> SyncJob:
    job = await run_command_job(
        ctx.session,
        user=ctx.user,
        connector_id=ctx.connector_id,
        company_id=ctx.company.id,
        action=action,
        payload=payload,
    )
    if job.status in ("SUCCEEDED", "UNCERTAIN"):
        from app.domains.documents.service import invalidate_tally_masters_cache

        kind = CATALOG[segment][0] if segment in CATALOG else None
        invalidate_tally_masters_cache(ctx.company.id, kind)
    return job


async def create_master(ctx: CompanyContext, segment: str, data: dict[str, Any]) -> SyncJob:
    if segment in CREATE_ONLY_SEGMENT_ACTIONS:
        act = CREATE_ONLY_SEGMENT_ACTIONS[segment]
    elif segment in SEGMENT_ACTIONS:
        act = SEGMENT_ACTIONS[segment][0]
    else:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, f"Mutations not supported for {segment}")
    return await _mutate(ctx, act, {**_base(ctx), **data}, segment=segment)


async def update_master(ctx: CompanyContext, segment: str, target_name: str, data: dict[str, Any]) -> SyncJob:
    if segment not in SEGMENT_ACTIONS:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, f"Mutations not supported for {segment}")
    act = SEGMENT_ACTIONS[segment][1]
    return await _mutate(ctx, act, {**_base(ctx), "target_name": target_name, **data}, segment=segment)


async def delete_master(ctx: CompanyContext, segment: str, target_name: str) -> SyncJob:
    if segment not in SEGMENT_ACTIONS:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, f"Mutations not supported for {segment}")
    act = SEGMENT_ACTIONS[segment][2]
    return await _mutate(ctx, act, {**_base(ctx), "target_name": target_name}, segment=segment)
