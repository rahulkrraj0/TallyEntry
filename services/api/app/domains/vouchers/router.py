"""Vouchers: all of them, one by GUID, and the typed lists behind Sales, Purchase, Payment, Receipt, Contra, Journal, Credit/Debit Notes."""

from datetime import date

from fastapi import APIRouter, Depends, Query, Response

from app.core.dependencies import CompanyContext, get_company_context
from app.domains.shared.mutations import MutationResult, mutation_response
from app.domains.shared.reads import connector_read
from app.domains.vouchers import schemas as s
from app.domains.vouchers import service

router = APIRouter(prefix="/companies", tags=["Vouchers"])

_PERIOD = "Defaults to the last 31 days when no dates are given."


@router.get("/{company_id}/vouchers", response_model=s.VoucherPageOut, description="All vouchers in a period. " + _PERIOD)
async def list_all_vouchers(
    start: date | None = Query(None, alias="from"),
    end: date | None = Query(None, alias="to"),
    type: list[str] | None = Query(None, description="Voucher type name; repeat for several"),
    ledger: str | None = Query(None, max_length=255, description="Only vouchers touching this ledger"),
    search: str | None = Query(None, max_length=200, description="Number, reference, party or narration contains"),
    include_entries: bool = False,
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0),
    ctx: CompanyContext = Depends(get_company_context),
):
    return await connector_read(
        service.list_vouchers(ctx, types=type, ledger=ledger, search=search, start=start, end=end, include_entries=include_entries, limit=limit, offset=offset)
    )


@router.get("/{company_id}/vouchers/{guid}", response_model=s.VoucherDetailOut)
async def get_voucher(guid: str, ctx: CompanyContext = Depends(get_company_context)):
    return await connector_read(service.get_voucher(ctx, guid))


@router.post("/{company_id}/vouchers", response_model=MutationResult, description="Post an accounting voucher of any type.")
async def create_voucher(body: s.VoucherCreate, response: Response, ctx: CompanyContext = Depends(get_company_context)):
    return mutation_response(await service.create_voucher(ctx, None, body), response)


@router.patch(
    "/{company_id}/vouchers/{guid}",
    response_model=MutationResult,
    description="Safely alters an existing Tally voucher by GUID. The Bridge requires the original VCHKEY and REMOTEID and rejects duplicate creation.",
)
async def update_voucher(guid: str, body: s.VoucherCreate, response: Response, ctx: CompanyContext = Depends(get_company_context)):
    return mutation_response(await service.update_voucher(ctx, guid, body), response)


@router.post("/{company_id}/vouchers/{guid}/cancel", response_model=MutationResult)
async def cancel_voucher(guid: str, body: s.VoucherCancel, response: Response, ctx: CompanyContext = Depends(get_company_context)):
    return mutation_response(await service.cancel_voucher(ctx, guid, body.voucher_type), response)


def _register(segment: str, base: str) -> None:
    async def list_endpoint(
        start: date | None = Query(None, alias="from"),
        end: date | None = Query(None, alias="to"),
        ledger: str | None = Query(None, max_length=255),
        search: str | None = Query(None, max_length=200),
        include_entries: bool = False,
        limit: int = Query(100, ge=1, le=500),
        offset: int = Query(0, ge=0),
        ctx: CompanyContext = Depends(get_company_context),
    ):
        return await connector_read(
            service.list_vouchers(ctx, family=segment, ledger=ledger, search=search, start=start, end=end, include_entries=include_entries, limit=limit, offset=offset)
        )

    async def create_endpoint(body: s.VoucherCreate, response: Response, ctx: CompanyContext = Depends(get_company_context)):
        return mutation_response(await service.create_voucher(ctx, segment, body), response)

    name = segment.replace("-", "_")
    list_endpoint.__name__, create_endpoint.__name__ = f"list_{name}", f"create_{name}"
    router.add_api_route(
        f"/{{company_id}}/{segment}", list_endpoint, methods=["GET"], response_model=s.VoucherPageOut,
        description=f"{base} vouchers, including custom voucher types derived from {base}. " + _PERIOD,
    )
    router.add_api_route(f"/{{company_id}}/{segment}", create_endpoint, methods=["POST"], response_model=MutationResult)


for _segment, _base in service.FAMILIES.items():
    _register(_segment, _base)
