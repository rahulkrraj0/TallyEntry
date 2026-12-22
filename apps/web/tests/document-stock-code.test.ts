import assert from "node:assert/strict";
import test from "node:test";

import { stockItemCodeFromInvoice } from "../features/documents/stock-item-code.ts";

test("prefers an invoice product code and falls back to HSN", () => {
  assert.equal(stockItemCodeFromInvoice({ product_code: " SKU-1 ", hsn_code: "6205" }), "SKU-1");
  assert.equal(stockItemCodeFromInvoice({ product_code: "", hsn_code: "6205" }), "6205");
  assert.equal(stockItemCodeFromInvoice({ hsn_code: "" }), "");
});
