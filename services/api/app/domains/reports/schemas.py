from datetime import date
from decimal import Decimal

from pydantic import BaseModel

from app.domains.shared.group_tree import Nature
from app.domains.shared.tally_values import Balance
from app.domains.vouchers.schemas import VoucherSummary


class Period(BaseModel):
    from_date: date | None = None
    to_date: date | None = None


# ---- trial balance ----
class TrialLedger(BaseModel):
    name: str
    group: str
    opening: Balance
    closing: Balance


class TrialGroup(BaseModel):
    group: str
    nature: Nature
    ledgers: list[TrialLedger]
    closing: Balance


class TrialBalanceOut(BaseModel):
    period: Period
    groups: list[TrialGroup]
    total_debit: Decimal
    total_credit: Decimal
    difference: Decimal
    balanced: bool
    notes: list[str]


# ---- profit & loss / balance sheet ----
class AmountLine(BaseModel):
    name: str
    amount: Decimal


class GroupLine(BaseModel):
    group: str
    amount: Decimal
    ledgers: list[AmountLine]


class ProfitLossOut(BaseModel):
    period: Period
    opening_stock: Decimal
    closing_stock: Decimal
    direct_income: list[GroupLine]
    direct_expense: list[GroupLine]
    indirect_income: list[GroupLine]
    indirect_expense: list[GroupLine]
    total_direct_income: Decimal
    total_direct_expense: Decimal
    gross_profit: Decimal
    total_indirect_income: Decimal
    total_indirect_expense: Decimal
    net_profit: Decimal
    notes: list[str]


class BalanceSheetOut(BaseModel):
    period: Period
    liabilities: list[GroupLine]
    assets: list[GroupLine]
    unclassified: list[GroupLine]
    net_profit: Decimal
    total_liabilities: Decimal
    total_assets: Decimal
    difference: Decimal
    balanced: bool
    notes: list[str]


# ---- ledger statements (ledger report, cash book, bank book) ----
class StatementLine(BaseModel):
    date: date | None
    voucher_guid: str
    voucher_type: str
    voucher_number: str
    particulars: str
    narration: str
    debit: Decimal
    credit: Decimal
    balance: Balance


class StatementOut(BaseModel):
    ledger: str
    group: str
    period: Period
    opening: Balance
    lines: list[StatementLine]
    total_debit: Decimal
    total_credit: Decimal
    closing: Balance
    tally_closing: Balance | None
    reconciles: bool | None


class BooksOut(BaseModel):
    period: Period
    books: list[StatementOut]


# ---- receivables / payables ----
class PartyLine(BaseModel):
    name: str
    group: str
    outstanding: Balance
    due: Decimal


class OutstandingOut(BaseModel):
    kind: str
    as_on: date | None
    parties: list[PartyLine]
    total_due: Decimal
    total_advance: Decimal
    net_due: Decimal
    notes: list[str]


# ---- registers / daybook ----
class MonthTotal(BaseModel):
    month: str
    count: int
    amount: Decimal


class TypeTotal(BaseModel):
    voucher_type: str
    count: int
    amount: Decimal


class RegisterOut(BaseModel):
    kind: str
    from_date: date | None = None
    to_date: date | None = None
    items: list[VoucherSummary]
    monthly: list[MonthTotal]
    total_amount: Decimal
    cancelled_count: int
    total: int
    limit: int
    offset: int


class DaybookOut(BaseModel):
    from_date: date | None = None
    to_date: date | None = None
    items: list[VoucherSummary]
    totals_by_type: list[TypeTotal]
    total_amount: Decimal
    cancelled_count: int
    total: int
    limit: int
    offset: int


# ---- stock report ----
class StockReportLine(BaseModel):
    name: str
    unit: str
    opening_quantity: Decimal
    inward_quantity: Decimal
    outward_quantity: Decimal
    closing_quantity: Decimal
    closing_value: Decimal
    reconciles: bool | None


class StockReportGroup(BaseModel):
    group: str
    items: list[StockReportLine]
    closing_value: Decimal


class StockReportOut(BaseModel):
    from_date: date | None = None
    to_date: date | None = None
    groups: list[StockReportGroup]
    total_closing_value: Decimal
    notes: list[str]


# ---- lightweight dashboard summary ----
class DashboardRegisterSummary(BaseModel):
    total_amount: Decimal
    live_count: int
    cancelled_count: int


class DashboardOutstandingSummary(BaseModel):
    total_due: Decimal
    total_advance: Decimal
    net_due: Decimal
    party_count: int


class DashboardBalanceSummary(BaseModel):
    balance: Balance
    ledger_count: int


class DashboardSummaryOut(BaseModel):
    from_date: date
    to_date: date
    generated_at: str
    cached: bool = False
    sales: DashboardRegisterSummary | None = None
    purchases: DashboardRegisterSummary | None = None
    vouchers_error: str | None = None
    receivables: DashboardOutstandingSummary
    payables: DashboardOutstandingSummary
    cash: DashboardBalanceSummary
    bank: DashboardBalanceSummary
