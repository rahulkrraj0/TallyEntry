from datetime import date

from fastapi import APIRouter, Depends, Query

from app.core.dependencies import CompanyContext, get_company_context
from app.domains.reports import schemas as s
from app.domains.reports import service
from app.domains.shared.reads import connector_read
from app.domains.vouchers import schemas as voucher_s

router = APIRouter(prefix="/companies/{company_id}/reports", tags=["Reports"])

FROM = Query(None, alias="from", description="Period start (YYYY-MM-DD)")
TO = Query(None, alias="to", description="Period end (YYYY-MM-DD)")
AS_ON = Query(None, alias="as_on", description="Position as on this date")
_LAST31 = " Defaults to the last 31 days when no dates are given."
_LAST7 = " Returns the 10 latest transactions by default within the last 7 days. Date ranges are limited to 7 days."


@router.get("/daybook", response_model=s.DaybookOut, description="Every voucher of a day (`date`) or period." + " Defaults to today.")
async def daybook(
    day: date | None = Query(None, alias="date"), start: date | None = FROM, end: date | None = TO,
    limit: int = Query(200, ge=1, le=1000), offset: int = Query(0, ge=0), ctx: CompanyContext = Depends(get_company_context),
):
    return await connector_read(service.daybook(ctx, day=day, start=start, end=end, limit=limit, offset=offset))


@router.get("/ledger", response_model=voucher_s.VoucherPageOut, description="Ledger vouchers using the All Vouchers list flow.")
async def ledger_report(
    ledger: str = Query(..., min_length=1, max_length=255), start: date | None = FROM, end: date | None = TO,
    limit: int = Query(100, ge=1, le=500), offset: int = Query(0, ge=0),
    ctx: CompanyContext = Depends(get_company_context),
):
    return await connector_read(service.ledger_report(ctx, ledger=ledger, start=start, end=end, limit=limit, offset=offset))


@router.get("/trial-balance", response_model=s.TrialBalanceOut)
async def trial_balance(start: date | None = FROM, end: date | None = TO, hide_zero: bool = True, ctx: CompanyContext = Depends(get_company_context)):
    return await connector_read(service.trial_balance(ctx, start=start, end=end, hide_zero=hide_zero))


@router.get("/profit-loss", response_model=s.ProfitLossOut)
async def profit_loss(start: date | None = FROM, end: date | None = TO, hide_zero: bool = True, ctx: CompanyContext = Depends(get_company_context)):
    return await connector_read(service.profit_loss(ctx, start=start, end=end, hide_zero=hide_zero))


@router.get("/balance-sheet", response_model=s.BalanceSheetOut)
async def balance_sheet(end: date | None = Query(None, alias="as_on"), hide_zero: bool = True, ctx: CompanyContext = Depends(get_company_context)):
    return await connector_read(service.balance_sheet(ctx, end=end, hide_zero=hide_zero))


@router.get("/cash-book", response_model=s.BooksOut, description="One statement per cash ledger (group Cash-in-Hand and its sub-groups)." + _LAST31)
async def cash_book(start: date | None = FROM, end: date | None = TO, ctx: CompanyContext = Depends(get_company_context)):
    return await connector_read(service.books(ctx, groups=["Cash-in-Hand"], start=start, end=end))


@router.get("/bank-book", response_model=s.BooksOut, description="One statement per bank ledger (Bank Accounts / Bank OD A/c and sub-groups)." + _LAST31)
async def bank_book(start: date | None = FROM, end: date | None = TO, ctx: CompanyContext = Depends(get_company_context)):
    return await connector_read(service.books(ctx, groups=["Bank Accounts", "Bank OD A/c"], start=start, end=end))


@router.get("/receivables", response_model=s.OutstandingOut)
async def receivables(end: date | None = AS_ON, hide_zero: bool = True, ctx: CompanyContext = Depends(get_company_context)):
    return await connector_read(service.outstanding(ctx, kind="receivable", end=end, hide_zero=hide_zero))


@router.get("/payables", response_model=s.OutstandingOut)
async def payables(end: date | None = AS_ON, hide_zero: bool = True, ctx: CompanyContext = Depends(get_company_context)):
    return await connector_read(service.outstanding(ctx, kind="payable", end=end, hide_zero=hide_zero))


@router.get("/sales-register", response_model=s.RegisterOut, description="Sales vouchers with monthly totals." + _LAST31)
async def sales_register(
    start: date | None = FROM, end: date | None = TO, limit: int = Query(200, ge=1, le=1000), offset: int = Query(0, ge=0),
    ctx: CompanyContext = Depends(get_company_context),
):
    return await connector_read(service.register(ctx, family="sales", start=start, end=end, limit=limit, offset=offset))


@router.get("/purchase-register", response_model=s.RegisterOut, description="Purchase vouchers with monthly totals." + _LAST31)
async def purchase_register(
    start: date | None = FROM, end: date | None = TO, limit: int = Query(200, ge=1, le=1000), offset: int = Query(0, ge=0),
    ctx: CompanyContext = Depends(get_company_context),
):
    return await connector_read(service.register(ctx, family="purchases", start=start, end=end, limit=limit, offset=offset))


@router.get("/stock", response_model=s.StockReportOut, description="Stock by group: opening, inward, outward, closing." + _LAST31)
async def stock_report(start: date | None = FROM, end: date | None = TO, ctx: CompanyContext = Depends(get_company_context)):
    return await connector_read(service.stock_report(ctx, start=start, end=end))


@router.get(
    "/dashboard-summary",
    response_model=s.DashboardSummaryOut,
    description=(
        "All 6 dashboard figures fetched sequentially in 4 lightweight Tally reads "
        "(groups, ledgers, voucher types, sales+purchase summaries) with short caching to avoid overloading Tally."
    ),
)
async def dashboard_summary(
    refresh: bool = Query(False, description="Bypass the 60s cache (still subject to a 10s cooldown)"),
    ctx: CompanyContext = Depends(get_company_context),
):
    return await connector_read(service.dashboard_summary(ctx, refresh=refresh))
