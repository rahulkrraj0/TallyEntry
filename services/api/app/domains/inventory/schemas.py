from datetime import date
from decimal import Decimal

from pydantic import BaseModel

from app.domains.masters.catalog.schemas import StockPosition


class StockLine(BaseModel):
    name: str
    group: str
    unit: str
    closing: StockPosition


class StockGroupTotal(BaseModel):
    group: str
    items: int
    value: Decimal


class StockSummaryOut(BaseModel):
    as_on: date | None
    items: list[StockLine]
    groups: list[StockGroupTotal]
    total_value: Decimal
    total: int
    limit: int
    offset: int


class ValuationLine(BaseModel):
    name: str
    group: str
    unit: str
    opening_value: Decimal
    closing_quantity: Decimal
    closing_rate: Decimal
    closing_value: Decimal
    change: Decimal
    share_percent: Decimal


class ValuationOut(BaseModel):
    as_on: date | None
    basis: str
    items: list[ValuationLine]
    total_opening_value: Decimal
    total_closing_value: Decimal
    total: int
    limit: int
    offset: int


class MovementLine(BaseModel):
    date: date | None
    voucher_guid: str
    voucher_type: str
    voucher_number: str
    party: str
    stock_item: str
    godown: str
    batch_name: str = ""
    unit: str
    direction: str
    quantity: Decimal
    rate: Decimal
    amount: Decimal


class UnitTotals(BaseModel):
    unit: str
    in_quantity: Decimal
    in_value: Decimal
    out_quantity: Decimal
    out_value: Decimal


class MovementsOut(BaseModel):
    from_date: date | None = None
    to_date: date | None = None
    items: list[MovementLine]
    totals_by_unit: list[UnitTotals]
    total: int
    limit: int
    offset: int


class GodownLine(BaseModel):
    name: str
    parent: str
    items_moved: int
    in_value: Decimal
    out_value: Decimal
    totals_by_unit: list[UnitTotals]


class GodownsOut(BaseModel):
    from_date: date | None = None
    to_date: date | None = None
    basis: str
    godowns: list[GodownLine]
