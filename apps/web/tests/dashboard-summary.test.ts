import assert from "node:assert/strict";
import { describe, it } from "node:test";

import { isPositiveDecimal, sumAssetBalances, summarizeBooks } from "../features/dashboard/summary-math.ts";

describe("dashboard summary math", () => {
  it("sums debit asset balances without floating-point drift", () => {
    const result = sumAssetBalances([
      { amount: "0.10", side: "Dr" },
      { amount: "0.20", side: "Dr" },
      { amount: "1000000000000.05", side: "Dr" },
    ]);
    assert.deepEqual(result, { amount: "1000000000000.35", side: "Dr" });
  });

  it("nets credit overdrafts against debit bank balances", () => {
    const positive = sumAssetBalances([
      { amount: "50000.00", side: "Dr" },
      { amount: "12500.25", side: "Cr" },
    ]);
    assert.deepEqual(positive, { amount: "37499.75", side: "Dr" });

    const overdraft = sumAssetBalances([
      { amount: "10000.00", side: "Dr" },
      { amount: "25000.50", side: "Cr" },
    ]);
    assert.deepEqual(overdraft, { amount: "15000.50", side: "Cr" });
  });

  it("returns zero with empty side when empty or balanced to zero", () => {
    assert.deepEqual(sumAssetBalances([]), { amount: "0.00", side: "" });
    assert.deepEqual(
      sumAssetBalances([
        { amount: "100.00", side: "Dr" },
        { amount: "100", side: "Cr" },
      ]),
      { amount: "0.00", side: "" },
    );
  });

  it("prefers tally_closing when available and flags unreconciled books", () => {
    const summary = summarizeBooks([
      {
        closing: { amount: "100.00", side: "Dr" },
        tally_closing: { amount: "120.50", side: "Dr" },
        reconciles: false,
      },
      {
        closing: { amount: "79.50", side: "Dr" },
        tally_closing: null,
        reconciles: null,
      },
    ]);
    assert.deepEqual(summary, {
      total: { amount: "200.00", side: "Dr" },
      ledgerCount: 2,
      hasMismatch: true,
    });
  });

  it("handles high-precision decimals safely", () => {
    const result = sumAssetBalances([
      { amount: "12.3456", side: "Dr" },
      { amount: "0.0044", side: "Dr" },
    ]);
    assert.deepEqual(result, { amount: "12.35", side: "Dr" });
  });

  it("checks strictly positive decimal strings", () => {
    assert.equal(isPositiveDecimal("0.01"), true);
    assert.equal(isPositiveDecimal("100"), true);
    assert.equal(isPositiveDecimal("0.00"), false);
    assert.equal(isPositiveDecimal("-5.00"), false);
    assert.equal(isPositiveDecimal(null), false);
  });
});
