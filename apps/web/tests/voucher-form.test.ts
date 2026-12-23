import assert from "node:assert/strict";
import { describe, it } from "node:test";

import { createBody, populatedBillAllocations, voucherFormSchema } from "../features/vouchers/form-schema.ts";

const base = {
  voucher_type: "Purchase",
  date: "2026-11-20",
  narration: "Office supplies",
  auto_number: false,
  voucher_number: "MY-PUR-17",
  supplier_reference: "SELLER-INV-42",
  lines: [
    { ledger: "Supplier", amount: "100.00", is_debit: true, is_party: true, bill_ref: "" },
    { ledger: "Purchase Account", amount: "100.00", is_debit: false, is_party: false, bill_ref: "" },
  ],
};

describe("purchase voucher references", () => {
  it("sends our voucher number and the seller reference as separate fields", () => {
    const values = voucherFormSchema.parse(base);
    const body = createBody(values);
    assert.equal(body.voucher_number, "MY-PUR-17");
    assert.equal(body.supplier_reference, "SELLER-INV-42");
    assert.equal(body.reference, undefined);
  });

  it("rejects a manual voucher number while Tally auto-numbering is enabled", () => {
    const result = voucherFormSchema.safeParse({ ...base, auto_number: true });
    assert.equal(result.success, false);
  });

  it("keeps the existing reference field for non-purchase vouchers", () => {
    const values = voucherFormSchema.parse({
      ...base,
      voucher_type: "Journal",
      reference: "MY-JOURNAL-1",
    });
    const body = createBody(values);
    assert.equal(body.reference, "MY-JOURNAL-1");
    assert.equal(body.supplier_reference, undefined);
  });

  it("does not show empty or zero-value bill allocations when editing", () => {
    assert.deepEqual(populatedBillAllocations([
      { name: "", bill_type: "New Ref", amount: "0" },
      { name: "INV-17", bill_type: "Agst Ref", amount: "100.00" },
    ]), [{ name: "INV-17", bill_type: "Agst Ref", amount: "100.00" }]);
  });

  it("includes bill allocations and inventory lines when editing a voucher", () => {
    const values = voucherFormSchema.parse({
      ...base,
      lines: [
        {
          ...base.lines[0],
          bill_allocations: [{ name: "INV-17", bill_type: "Agst Ref", amount: "100.00" }],
        },
        base.lines[1],
      ],
      inventory: [{
        stock_item: "Widget",
        godown: "Main Location",
        quantity: "2",
        unit: "Nos",
        rate: "50",
        amount: "100.00",
        direction: "out",
      }],
    });
    const body = createBody(values) as {
      lines: Array<{ bill_allocations?: Array<{ name: string; bill_type: string; amount: string }> }>;
      inventory: Array<{ stock_item: string; batch_name: string; quantity: string; direction: string }>;
    };
    assert.deepEqual(body.lines[0]?.bill_allocations, [
      { name: "INV-17", bill_type: "Agst Ref", amount: "100" },
    ]);
    assert.deepEqual(body.inventory, [{
      stock_item: "Widget",
      godown: "Main Location",
      batch_name: "",
      quantity: "2",
      unit: "Nos",
      rate: "50",
      amount: "100",
      direction: "out",
    }]);
  });
});

describe("inventory accounting allocations", () => {
  const sales = {
    ...base,
    voucher_type: "Sales",
    lines: [
      { ledger: "Cash", amount: "500.00", is_debit: true, is_party: false, bill_ref: "" },
      { ledger: "Sales Acc", amount: "100.00", is_debit: false, is_party: false, bill_ref: "" },
    ],
    inventory: [{
      stock_item: "Bra Cam",
      godown: "Main Location",
      batch_name: "",
      accounting_ledger: "Sales Acc",
      quantity: "1",
      unit: "doz",
      rate: "400",
      amount: "400.00",
      direction: "out" as const,
    }],
  };

  it("includes a mapped stock line in the balance and preserves its ledger mapping", () => {
    const values = voucherFormSchema.parse(sales);
    const body = createBody(values) as {
      lines: Array<{ ledger: string; amount: string; is_debit: boolean }>;
      inventory: Array<{ accounting_ledger?: string }>;
    };

    assert.equal(body.lines.length, 2);
    assert.equal(body.inventory[0]?.accounting_ledger, "Sales Acc");
  });

  it("does not count an inventory amount without an accounting ledger", () => {
    const result = voucherFormSchema.safeParse({
      ...sales,
      inventory: [{ ...sales.inventory[0], accounting_ledger: "" }],
    });
    assert.equal(result.success, false);
  });

  it("allows a single party ledger line when stock items carry the offsetting accounting ledger", () => {
    const values = voucherFormSchema.parse({
      ...sales,
      lines: [{ ledger: "Cash", amount: "400.00", is_debit: true, is_party: true, bill_ref: "" }],
    });
    const body = createBody(values) as {
      lines: Array<{ ledger: string; amount: string }>;
      inventory: Array<{ accounting_ledger?: string }>;
    };
    assert.equal(body.lines.length, 1);
    assert.equal(body.inventory[0]?.accounting_ledger, "Sales Acc");
  });

  it("rejects a single ledger line when no stock item is mapped to an accounting ledger", () => {
    const result = voucherFormSchema.safeParse({
      ...sales,
      lines: [{ ledger: "Cash", amount: "400.00", is_debit: true, is_party: true, bill_ref: "" }],
      inventory: [{ ...sales.inventory[0], accounting_ledger: "" }],
    });
    assert.equal(result.success, false);
  });
});
