from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from fastapi import HTTPException, status

from app.core.dependencies import CompanyContext
from app.domains.jobs.models import SyncJob
from app.domains.jobs.service import run_command_job
from app.domains.shared.group_tree import GroupTree
from app.domains.shared.reads import base_payload, fetch_all_vouchers, fetch_masters, fetch_voucher_page, new_reference
from app.domains.vouchers import schemas as s
from app.websocket.dispatcher import PayloadNotSupported
from app.websocket.protocol import ACTION_VOUCHER_CANCEL, ACTION_VOUCHER_CREATE, ACTION_VOUCHER_UPDATE

DEFAULT_WINDOW_DAYS = 31
GUID_LOOKUP_FROM = date(2000, 1, 1)

# URL segment -> Tally's base voucher type
FAMILIES: dict[str, str] = {
    "sales": "Sales",
    "purchases": "Purchase",
    "payments": "Payment",
    "receipts": "Receipt",
    "contras": "Contra",
    "journals": "Journal",
    "credit-notes": "Credit Note",
    "debit-notes": "Debit Note",
}


def optional_period(start: date | None, end: date | None) -> tuple[date | None, date | None]:
    """No dates -> unfiltered (all entries, newest first). Any supplied dates are validated and passed through."""
    if start is not None and end is not None and start > end:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "'from' must not be after 'to'")
    return start, end


def resolve_period(start: date | None, end: date | None, today: date | None = None) -> tuple[date, date]:
    """No dates -> the last 31 days. One date -> a sensible partner for it. Never an open-ended scan of the whole book."""
    today = today or date.today()
    if start is None and end is None:
        return today - timedelta(days=DEFAULT_WINDOW_DAYS - 1), today
    if start is None:
        return end - timedelta(days=DEFAULT_WINDOW_DAYS - 1), end
    if end is None:
        end = max(today, start)
    if start > end:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "'from' must not be after 'to'")
    return start, end


def _date(value: str) -> date | None:
    try:
        return date.fromisoformat(value)
    except ValueError:
        return None


def to_summary(v: dict[str, Any], *, detail: bool) -> s.VoucherSummary | s.VoucherDetailOut:
    base = dict(
        guid=v["guid"], voucher_type=v["voucher_type"], number=v["number"], date=_date(v["date"]), reference=v["reference"],
        party=v["party"], narration=v["narration"], amount=Decimal(v["amount"]), is_cancelled=v["cancelled"], is_optional=v["optional"],
    )
    if not detail:
        return s.VoucherSummary(**base)
    return s.VoucherDetailOut(
        **base,
        remote_id=v.get("remote_id", ""),
        entries=[
            s.EntryOut(
                ledger=e["ledger"],
                amount=Decimal(e["amount"]),
                side="Dr" if e["is_debit"] else "Cr",
                has_bill_allocation=bool(e.get("has_bill_allocation")),
                bill_allocations=[
                    s.BillAllocationOut(name=a["name"], bill_type=a["bill_type"], amount=Decimal(a["amount"]))
                    for a in e.get("bill_allocations", [])
                ],
            )
            for e in v["entries"]
        ],
        inventory=[
            s.InventoryLineOut(
                stock_item=i["stock_item"], godown=i["godown"], batch_name=i.get("batch_name", ""),
                accounting_ledger=i.get("accounting_ledger", "") or "",
                quantity=Decimal(i["quantity"]), unit=i["unit"],
                rate=Decimal(i["rate"]), amount=Decimal(i["amount"]), direction="in" if i["is_inward"] else "out",
            )
            for i in v["inventory"]
        ],
    )


async def family_type_names(ctx: CompanyContext, base: str) -> list[str]:
    """The base type plus every custom voucher type derived from it (Tally lets a company define e.g. 'Tax Invoice' under Sales)."""
    rows = await fetch_masters(ctx, "voucher_type")
    tree = GroupTree(rows)
    names = {base}
    names.update(r["name"] for r in rows if tree.primary(r["name"]).lower() == base.lower())
    return sorted(names, key=str.lower)


async def list_vouchers(
    ctx: CompanyContext,
    *,
    family: str | None = None,
    types: list[str] | None = None,
    ledger: str | None = None,
    search: str | None = None,
    start: date | None = None,
    end: date | None = None,
    include_entries: bool = False,
    limit: int = 100,
    offset: int = 0,
) -> s.VoucherPageOut:
    start, end = optional_period(start, end)
    wanted = list(types or [])
    if family:
        wanted = await family_type_names(ctx, FAMILIES[family])
    needle = search.strip().lower() if search else ""

    if needle:
        # Text search is done here (Tally is not asked to filter on free text), so read the whole period, then page.
        rows = await fetch_all_vouchers(ctx, start=start, end=end, types=wanted or None, ledger=ledger, include_entries=include_entries)
        rows = [v for v in rows if needle in " ".join((v["number"], v["reference"], v["party"], v["narration"])).lower()]
        total, page = len(rows), rows[offset : offset + limit]
    else:
        result = await fetch_voucher_page(
            ctx, start=start, end=end, types=wanted or None, ledger=ledger, include_entries=include_entries, limit=limit, offset=offset
        )
        total, page = result.get("total", 0), result.get("vouchers", [])
    return s.VoucherPageOut(
        items=[to_summary(v, detail=include_entries) for v in page], total=total, limit=limit, offset=offset, from_date=start, to_date=end
    )


async def get_voucher(ctx: CompanyContext, guid: str) -> s.VoucherDetailOut:
    page = await fetch_voucher_page(
        ctx, start=GUID_LOOKUP_FROM, end=date.today() + timedelta(days=366), guid=guid, include_entries=True, limit=1, offset=0
    )
    if not page.get("vouchers"):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Voucher not found")
    return to_summary(page["vouchers"][0], detail=True)  # type: ignore[return-value]


def _voucher_lines(body: s.VoucherCreate) -> list[dict[str, Any]]:
    lines = [line.model_dump(mode="json") for line in body.lines]
    lines.extend(
        {
            "ledger": line.accounting_ledger,
            "amount": format(line.amount, "f"),
            "is_debit": line.direction == "in",
            "is_party": False,
            "is_inventory_accounting": True,
            "bill_allocations": [],
        }
        for line in body.inventory or []
        if line.accounting_ledger
    )
    return lines


async def create_voucher(ctx: CompanyContext, family: str | None, body: s.VoucherCreate) -> SyncJob:
    voucher_type = body.voucher_type
    if family:
        base = FAMILIES[family]
        allowed = await family_type_names(ctx, base)
        voucher_type = voucher_type or base
        if voucher_type.lower() not in {n.lower() for n in allowed}:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, f"'{voucher_type}' is not a {base} voucher type")
    elif not voucher_type:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "voucher_type is required")
    payload = {
        **base_payload(ctx),
        "voucher_type": voucher_type,
        "date": body.date.isoformat(),
        "reference": body.reference or new_reference(),
        "voucher_number": body.voucher_number,
        "supplier_reference": body.supplier_reference,
        "narration": body.narration,
        "auto_number": body.auto_number,
        "lines": _voucher_lines(body),
        "inventory": [
            {
                **line.model_dump(mode="json"),
                "quantity": str(line.quantity),
                "rate": str(line.rate),
                "amount": str(line.amount),
            }
            for line in (body.inventory or [])
        ],
    }
    return await _run(ctx, ACTION_VOUCHER_CREATE, payload)


async def cancel_voucher(ctx: CompanyContext, guid: str, voucher_type: str) -> SyncJob:
    return await _run(ctx, ACTION_VOUCHER_CANCEL, {**base_payload(ctx), "voucher_type": voucher_type, "voucher_guid": guid})


async def update_voucher(ctx: CompanyContext, guid: str, body: s.VoucherCreate) -> SyncJob:
    if not guid.strip():
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "A voucher GUID is required to safely update a voucher.")
    payload = {
        **base_payload(ctx),
        "voucher_guid": guid,
        "voucher_type": body.voucher_type,
        "date": body.date.isoformat(),
        "reference": body.reference or new_reference(),
        "voucher_number": body.voucher_number,
        "supplier_reference": body.supplier_reference,
        "narration": body.narration,
        "auto_number": body.auto_number,
        "lines": _voucher_lines(body),
        "inventory": [
            {
                **line.model_dump(mode="json"),
                "quantity": str(line.quantity),
                "rate": str(line.rate),
                "amount": str(line.amount),
            }
            for line in (body.inventory or [])
        ],
    }
    return await _run(ctx, ACTION_VOUCHER_UPDATE, payload)


async def _run(ctx: CompanyContext, action: str, payload: dict[str, Any]) -> SyncJob:
    try:
        return await run_command_job(
            ctx.session, user=ctx.user, connector_id=ctx.connector_id, company_id=ctx.company.id, action=action, payload=payload
        )
    except PayloadNotSupported as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, str(exc))
