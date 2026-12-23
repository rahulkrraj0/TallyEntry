from decimal import Decimal
from typing import Generic, TypeVar

from pydantic import BaseModel, Field

from app.domains.shared.group_tree import Nature

T = TypeVar("T")


class Page(BaseModel, Generic[T]):
    items: list[T]
    total: int
    limit: int
    offset: int


class GroupOut(BaseModel):
    name: str
    parent: str
    primary_group: str
    nature: Nature
    is_revenue: bool
    affects_gross_profit: bool
    is_reserved: bool


class StockGroupOut(BaseModel):
    name: str
    parent: str


class StockCategoryOut(BaseModel):
    name: str


class StockPosition(BaseModel):
    quantity: Decimal = Decimal("0")
    rate: Decimal = Decimal("0")
    value: Decimal = Decimal("0")


class StockItemOut(BaseModel):
    name: str
    parent: str
    category: str
    product_code: str = ""
    hsn_code: str = ""
    unit: str
    opening: StockPosition
    closing: StockPosition


class UnitOut(BaseModel):
    name: str
    original_name: str = ""
    is_simple: bool
    base_unit: str
    additional_unit: str
    conversion: Decimal | None = None
    decimal_places: int | None = None


class GodownOut(BaseModel):
    name: str
    parent: str


class CostCentreOut(BaseModel):
    name: str
    parent: str
    category: str


class CostCategoryOut(BaseModel):
    name: str
    allocate_revenue: bool
    allocate_non_revenue: bool


class VoucherTypeOut(BaseModel):
    name: str
    parent: str
    base_type: str
    numbering_method: str
    is_active: bool


class MasterCreate(BaseModel):
    name: str
    parent: str = ""
    unit: str = ""
    category: str = ""
    product_code: str | None = Field(default=None, max_length=100)
    hsn_code: str | None = Field(default=None, max_length=50)
    opening_balance: Decimal = Decimal("0")
    opening_rate: Decimal = Decimal("0")
    is_simple: bool = True
    base_unit: str = ""
    original_name: str = ""
    additional_unit: str = ""
    conversion: Decimal | None = None
    decimal_places: int = 0
    allocate_revenue: bool = True
    allocate_non_revenue: bool = False


class MasterUpdate(BaseModel):
    name: str | None = None
    parent: str | None = None
    unit: str | None = None
    category: str | None = None
    product_code: str | None = Field(default=None, max_length=100)
    hsn_code: str | None = Field(default=None, max_length=50)
    is_simple: bool | None = None
    base_unit: str | None = None
    original_name: str | None = None
    additional_unit: str | None = None
    conversion: Decimal | None = None
    decimal_places: int | None = None
    allocate_revenue: bool | None = None
    allocate_non_revenue: bool | None = None
