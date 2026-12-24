from datetime import date
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, Field, field_validator, model_validator


class BillAllocationOut(BaseModel):
    name: str
    bill_type: str
    amount: Decimal


class EntryOut(BaseModel):
    ledger: str
    amount: Decimal
    side: Literal["Dr", "Cr"]
    has_bill_allocation: bool = False
    bill_allocations: list[BillAllocationOut] = Field(default_factory=list)


class InventoryLineOut(BaseModel):
    stock_item: str
    godown: str
    batch_name: str = ""
    accounting_ledger: str = ""
    quantity: Decimal
    unit: str
    rate: Decimal
    amount: Decimal
    direction: Literal["in", "out"]


class BillAllocationIn(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    bill_type: str = Field(min_length=1, max_length=100)
    amount: Decimal = Field(gt=0)

    @field_validator("name", "bill_type")
    @classmethod
    def _trim_required_text(cls, v: str) -> str:
        value = v.strip()
        if not value:
            raise ValueError("value cannot be blank")
        return value

    @field_validator("amount")
    @classmethod
    def _two_decimals(cls, v: Decimal) -> Decimal:
        if v != v.quantize(Decimal("0.01")):
            raise ValueError("bill allocation amounts support at most 2 decimals")
        return v


class VoucherInventoryLineIn(BaseModel):
    stock_item: str = Field(min_length=1, max_length=255)
    godown: str = Field(default="", max_length=255)
    batch_name: str = Field(default="", max_length=255)
    accounting_ledger: str | None = Field(default=None, max_length=255)
    quantity: Decimal = Field(gt=0)
    unit: str = Field(default="", max_length=100)
    rate: Decimal = Field(ge=0)
    amount: Decimal = Field(gt=0)
    direction: Literal["in", "out"]

    @field_validator("stock_item", "godown", "batch_name", "unit")
    @classmethod
    def _trim_text(cls, v: str) -> str:
        return v.strip()

    @field_validator("accounting_ledger")
    @classmethod
    def _trim_accounting_ledger(cls, v: str | None) -> str | None:
        value = v.strip() if v else ""
        return value or None

    @field_validator("quantity", "rate")
    @classmethod
    def _four_decimals(cls, v: Decimal) -> Decimal:
        if v != v.quantize(Decimal("0.0001")):
            raise ValueError("inventory quantities and rates support at most 4 decimals")
        return v

    @field_validator("amount")
    @classmethod
    def _two_decimals(cls, v: Decimal) -> Decimal:
        if v != v.quantize(Decimal("0.01")):
            raise ValueError("inventory amounts support at most 2 decimals")
        return v


class VoucherSummary(BaseModel):
    guid: str
    voucher_type: str
    number: str
    date: date | None
    reference: str
    party: str
    narration: str
    amount: Decimal
    is_cancelled: bool
    is_optional: bool


class VoucherDetailOut(VoucherSummary):
    remote_id: str = ""
    entries: list[EntryOut]
    inventory: list[InventoryLineOut]


class VoucherPageOut(BaseModel):
    items: list[VoucherSummary | VoucherDetailOut]
    total: int
    limit: int
    offset: int
    from_date: date | None = None
    to_date: date | None = None


class VoucherLineIn(BaseModel):
    ledger: str = Field(min_length=1, max_length=255)
    amount: Decimal = Field(gt=0)
    is_debit: bool
    is_party: bool = False
    bill_ref: str | None = Field(default=None, min_length=1, max_length=255)
    bill_allocations: list[BillAllocationIn] | None = Field(default=None, max_length=100)

    @field_validator("amount")
    @classmethod
    def _two_decimals(cls, v: Decimal) -> Decimal:
        if v != v.quantize(Decimal("0.01")):
            raise ValueError("amounts support at most 2 decimals")
        return v


class VoucherCreate(BaseModel):
    """A voucher with accounting and optional inventory lines."""

    voucher_type: str | None = Field(default=None, min_length=1, max_length=255, description="Defaults to the endpoint's base type; a custom type must derive from it")
    date: date
    reference: str | None = Field(default=None, min_length=1, max_length=255, description="Generated when omitted; the Bridge uses it to prove a posting after a lost reply")
    voucher_number: str | None = Field(default=None, min_length=1, max_length=255, description="Your manual voucher number; omit when Tally should auto-number")
    supplier_reference: str | None = Field(default=None, min_length=1, max_length=255, description="Seller's invoice/reference number for a purchase voucher")
    narration: str = Field(default="", max_length=2000)
    auto_number: bool = False
    lines: list[VoucherLineIn] = Field(min_length=1, max_length=200)
    inventory: list[VoucherInventoryLineIn] | None = Field(default=None, max_length=200)

    @model_validator(mode="after")
    def _balanced(self):
        if self.auto_number and self.voucher_number:
            raise ValueError("Turn off Tally auto-numbering to enter your own voucher number")
        mapped_inventory_count = sum(1 for line in (self.inventory or []) if line.accounting_ledger)
        if len(self.lines) + mapped_inventory_count < 2:
            raise ValueError("A voucher needs at least two accounting lines (ledger lines or stock items mapped to an accounting ledger)")
        debit = sum((l.amount for l in self.lines if l.is_debit), Decimal("0"))
        credit = sum((l.amount for l in self.lines if not l.is_debit), Decimal("0"))
        for line in self.inventory or []:
            if line.accounting_ledger:
                if line.direction == "in":
                    debit += line.amount
                else:
                    credit += line.amount
        if debit != credit:
            raise ValueError(f"Debit {debit} does not equal credit {credit}")
        if sum(1 for l in self.lines if l.is_party) > 1:
            raise ValueError("A voucher can have only one party ledger line")
        if any((line.bill_allocations or line.bill_ref) and not line.is_party for line in self.lines):
            raise ValueError("Bill allocations are only allowed on the party ledger line")
        for line in self.lines:
            if line.bill_allocations and sum((allocation.amount for allocation in line.bill_allocations), Decimal("0")) != line.amount:
                raise ValueError("Bill allocation amounts must equal the party ledger line amount")
        return self


class VoucherCancel(BaseModel):
    voucher_type: str = Field(min_length=1, max_length=255)
