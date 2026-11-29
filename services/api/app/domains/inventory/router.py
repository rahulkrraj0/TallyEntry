from datetime import date

from fastapi import APIRouter, Depends, Query

from app.core.dependencies import CompanyContext, get_company_context
from app.domains.inventory import schemas as s
from app.domains.inventory import service
from app.domains.shared.reads import connector_read

router = APIRouter(prefix="/companies/{company_id}/inventory", tags=["Inventory"])

_AS_ON = Query(None, alias="as_on", description="Closing position as on this date. Omit for Tally's current period.")
_PERIOD = "Defaults to the last 31 days when no dates are given."


@router.get("/stock-summary", response_model=s.StockSummaryOut)
async def stock_summary(
    search: str | None = Query(None, max_length=200), group: str | None = Query(None, max_length=255), as_on: date | None = _AS_ON,
    limit: int = Query(200, ge=1, le=1000), offset: int = Query(0, ge=0), ctx: CompanyContext = Depends(get_company_context),
):
    return await connector_read(service.stock_summary(ctx, search=search, group=group, as_on=as_on, limit=limit, offset=offset))


@router.get("/valuation", response_model=s.ValuationOut)
async def stock_valuation(
    search: str | None = Query(None, max_length=200), group: str | None = Query(None, max_length=255), as_on: date | None = _AS_ON,
    limit: int = Query(200, ge=1, le=1000), offset: int = Query(0, ge=0), ctx: CompanyContext = Depends(get_company_context),
):
    return await connector_read(service.valuation(ctx, search=search, group=group, as_on=as_on, limit=limit, offset=offset))


@router.get("/stock-movements", response_model=s.MovementsOut, description="Stock in / out lines of vouchers. " + _PERIOD)
async def stock_movements(
    start: date | None = Query(None, alias="from"), end: date | None = Query(None, alias="to"),
    item: str | None = Query(None, max_length=255), godown: str | None = Query(None, max_length=255),
    direction: str | None = Query(None, description="in | out"),
    limit: int = Query(200, ge=1, le=1000), offset: int = Query(0, ge=0), ctx: CompanyContext = Depends(get_company_context),
):
    return await connector_read(service.movements(ctx, start=start, end=end, item=item, godown=godown, direction=direction, limit=limit, offset=offset))


@router.get("/godowns", response_model=s.GodownsOut, description="Godowns with the stock that moved through each. " + _PERIOD)
async def godown_management(
    start: date | None = Query(None, alias="from"), end: date | None = Query(None, alias="to"), ctx: CompanyContext = Depends(get_company_context),
):
    return await connector_read(service.godowns(ctx, start=start, end=end))
