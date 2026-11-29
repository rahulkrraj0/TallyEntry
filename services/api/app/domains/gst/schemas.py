from datetime import date
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, Field, model_validator


class GSTDemoCompany(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    gstin: str = Field(pattern=r"^\d{2}[A-Z]{5}\d{4}[A-Z][1-9A-Z]Z[0-9A-Z]$")
    state: str = Field(min_length=1, max_length=100)
    state_code: str = Field(pattern=r"^\d{2}$")
    registration_type: Literal["Regular", "Composition", "Unregistered", "SEZ", "Deemed Export"]

    @model_validator(mode="after")
    def _gstin_matches_state(self):
        if self.gstin[:2] != self.state_code:
            raise ValueError("Company GSTIN prefix must match the company state code")
        return self


class GSTDemoParty(BaseModel):
    ledger_name: str = Field(min_length=1, max_length=255)
    gstin: str | None = Field(default=None, pattern=r"^\d{2}[A-Z]{5}\d{4}[A-Z][1-9A-Z]Z[0-9A-Z]$")
    state: str = Field(min_length=1, max_length=100)
    state_code: str = Field(pattern=r"^\d{2}$")

    @model_validator(mode="after")
    def _gstin_matches_state(self):
        if self.gstin and self.gstin[:2] != self.state_code:
            raise ValueError("Party GSTIN prefix must match the party state code")
        return self


class GSTDemoItem(BaseModel):
    stock_item: str = Field(min_length=1, max_length=255)
    quantity: Decimal = Field(gt=0)
    unit: str = Field(min_length=1, max_length=100)
    rate: Decimal = Field(ge=0)
    hsn: str = Field(min_length=1, max_length=20)
    taxable_value: Decimal = Field(ge=0)
    gst_rate: Decimal = Field(ge=0, le=100)

    @model_validator(mode="after")
    def _value_matches(self):
        if self.taxable_value != (self.quantity * self.rate).quantize(Decimal("0.01")):
            raise ValueError("Item taxable value must equal quantity multiplied by rate, rounded to 2 decimals")
        return self


class GSTDemoItemDefault(BaseModel):
    stock_item: str = Field(min_length=1, max_length=255)
    hsn: str = Field(min_length=1, max_length=20)
    gst_rate: Decimal = Field(ge=0, le=100)


class GSTDemoTax(BaseModel):
    component: Literal["CGST", "SGST", "IGST"]
    rate: Decimal = Field(ge=0, le=100)
    amount: Decimal = Field(ge=0)


class GSTDemoLedgerEntry(BaseModel):
    ledger: str = Field(min_length=1, max_length=255)
    side: Literal["Dr", "Cr"]
    amount: Decimal = Field(gt=0)


class GSTDemoVoucher(BaseModel):
    voucher_type: Literal["Sales", "Purchase"]
    shortcut: Literal["F8", "F9"]
    date: date
    invoice_number: str = Field(min_length=1, max_length=255)
    supplier_invoice_number: str | None = Field(default=None, max_length=255)
    party: GSTDemoParty
    place_of_supply: GSTDemoParty
    items: list[GSTDemoItem] = Field(min_length=1, max_length=200)
    tax_breakdown: list[GSTDemoTax] = Field(default_factory=list, max_length=6)
    ledger_entries: list[GSTDemoLedgerEntry] = Field(min_length=2, max_length=200)
    taxable_value: Decimal = Field(ge=0)
    invoice_total: Decimal = Field(gt=0)

    @model_validator(mode="after")
    def _check_invoice(self):
        if self.voucher_type == "Sales" and self.shortcut != "F8":
            raise ValueError("Sales vouchers use shortcut F8")
        if self.voucher_type == "Purchase" and self.shortcut != "F9":
            raise ValueError("Purchase vouchers use shortcut F9")
        if self.voucher_type == "Sales" and self.supplier_invoice_number:
            raise ValueError("Supplier invoice number is only valid on purchase vouchers")
        if self.taxable_value != sum((item.taxable_value for item in self.items), Decimal("0")):
            raise ValueError("Voucher taxable value must equal the sum of item taxable values")
        if self.invoice_total != self.taxable_value + sum((tax.amount for tax in self.tax_breakdown), Decimal("0")):
            raise ValueError("Invoice total must equal taxable value plus GST")
        if sum((entry.amount for entry in self.ledger_entries if entry.side == "Dr"), Decimal("0")) != sum(
            (entry.amount for entry in self.ledger_entries if entry.side == "Cr"), Decimal("0")
        ):
            raise ValueError("Voucher debit and credit entries must balance")
        party_side = "Dr" if self.voucher_type == "Sales" else "Cr"
        party_amount = sum(
            (entry.amount for entry in self.ledger_entries
             if entry.side == party_side and entry.ledger.casefold() == self.party.ledger_name.casefold()),
            Decimal("0"),
        )
        if party_amount != self.invoice_total:
            raise ValueError("Party ledger entry must equal the invoice total")

        return self


class GSTDemoDocument(BaseModel):
    company: GSTDemoCompany
    stock_item_defaults: list[GSTDemoItemDefault] = Field(default_factory=list, max_length=5000)
    vouchers: list[GSTDemoVoucher] = Field(min_length=1, max_length=500)

    @model_validator(mode="after")
    def _unique_invoice_numbers(self):
        names = [item.stock_item.casefold() for item in self.stock_item_defaults]
        if len(names) != len(set(names)):
            raise ValueError("Stock item defaults must be unique by stock item name")
        defaults = {item.stock_item.casefold(): item for item in self.stock_item_defaults}
        numbers = [voucher.invoice_number.casefold() for voucher in self.vouchers]
        if len(numbers) != len(set(numbers)):
            raise ValueError("Invoice numbers must be unique within the XML document")
        for voucher in self.vouchers:
            for item in voucher.items:
                default = defaults.get(item.stock_item.casefold())
                if default is not None and (not item.hsn or item.gst_rate < 0):
                    raise ValueError(f"Invalid GST defaults for stock item {item.stock_item}")
            components = {tax.component for tax in voucher.tax_breakdown}
            intra_state = self.company.state_code == voucher.place_of_supply.state_code
            if "IGST" in components and len(components) > 1:
                raise ValueError("IGST cannot be combined with CGST or SGST")
            if components & {"CGST", "SGST"} and components != {"CGST", "SGST"}:
                raise ValueError("Intra-state tax must include both CGST and SGST")
            if intra_state and "IGST" in components:
                raise ValueError("Same-state place of supply must use CGST and SGST")
            if not intra_state and components & {"CGST", "SGST"}:
                raise ValueError("Different-state place of supply must use IGST")

            expected: dict[str, Decimal] = {}
            for item in voucher.items:
                tax = (item.taxable_value * item.gst_rate / Decimal("100")).quantize(Decimal("0.01"))
                if intra_state:
                    expected["CGST"] = expected.get("CGST", Decimal("0")) + (tax / 2).quantize(Decimal("0.01"))
                    expected["SGST"] = expected.get("SGST", Decimal("0")) + (tax / 2).quantize(Decimal("0.01"))
                else:
                    expected["IGST"] = expected.get("IGST", Decimal("0")) + tax
            actual: dict[str, Decimal] = {}
            for tax in voucher.tax_breakdown:
                actual[tax.component] = actual.get(tax.component, Decimal("0")) + tax.amount
            expected = {key: value for key, value in expected.items() if value != 0}
            actual = {key: value for key, value in actual.items() if value != 0}
            if actual != expected:
                raise ValueError("Tax breakdown must match item GST rates and place of supply")
        return self


class GSTDemoXMLIn(BaseModel):
    xml: str = Field(min_length=1, max_length=5_000_000)


class GSTDemoXMLValidation(BaseModel):
    company: GSTDemoCompany
    vouchers: list[GSTDemoVoucher]
    voucher_count: int
    sales_count: int
    purchase_count: int
    sales_taxable_value: Decimal
    purchase_taxable_value: Decimal
    taxable_value: Decimal
    tax_total: Decimal
    tax_by_component: dict[str, Decimal]
    invoice_total: Decimal
    import_ready: Literal[False] = False
    note: str = "Validated as TallyEntry demo XML only; not ready for import into Tally."
