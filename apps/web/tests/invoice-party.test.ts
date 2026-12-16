import assert from "node:assert/strict";
import { describe, it } from "node:test";

import {
  applyPartySelection,
  applySellerBuyerSelection,
  buildInvoicePartyOptions,
  counterpartyRoleLabel,
} from "../features/documents/invoice-party.ts";

describe("invoice seller/buyer party selection", () => {
  it("asks for Buyer on Sales invoices and Seller on Purchase invoices", () => {
    assert.equal(counterpartyRoleLabel("Sales"), "Buyer");
    assert.equal(counterpartyRoleLabel("Purchase"), "Seller");
    assert.equal(counterpartyRoleLabel("Journal"), "Party");
  });

  it("includes both detected buyer/seller parties and Tally ledgers without duplicates", () => {
    const options = buildInvoicePartyOptions(
      {
        voucher_type: "Sales",
        party: "Aarti Vastralay",
        buyer_name: "Aarti Vastralay",
        seller_name: "M/S RADHEY KISHAN TRADERS",
      },
      [
        { id: "1", name: "Aarti Vastralay" },
        { id: "2", name: "TEZAS GARMENTS" },
      ],
    );

    assert.deepEqual(options, [
      { value: "Aarti Vastralay", label: "Aarti Vastralay (detected buyer)" },
      {
        value: "M/S RADHEY KISHAN TRADERS",
        label: "M/S RADHEY KISHAN TRADERS (detected seller · not in Tally)",
      },
      { value: "TEZAS GARMENTS", label: "TEZAS GARMENTS" },
    ]);
  });

  it("updates party, GSTIN, and party ledger line when selecting buyer or seller", () => {
    const voucher = {
      seller_name: "M/S RADHEY KISHAN TRADERS",
      seller_gstin: "09CXJPK6859F1ZW",
      buyer_name: "Aarti Vastralay",
      buyer_gstin: "09IXCPS4067N1ZK",
      total: "40068.00",
    };
    const edit = {
      index: 1,
      voucher_type: "Sales",
      date: "2026-11-23",
      reference: "637",
      narration: "Sales invoice 637",
      party: "",
      seller_name: "M/S RADHEY KISHAN TRADERS",
      buyer_name: "Aarti Vastralay",
      supplier_reference: null,
      gstin: "",
      place_of_supply: "",
      invoice_total: "40068.00",
      lines: [
        { ledger: "Sales Account", amount: "38160.00", side: "Cr" as const, is_party: false },
        { ledger: "Output CGST", amount: "954.00", side: "Cr" as const, is_party: false },
        { ledger: "Output SGST", amount: "954.00", side: "Cr" as const, is_party: false },
      ],
      inventory: [],
    };

    const withBuyer = applyPartySelection(edit, voucher, "Aarti Vastralay");
    assert.equal(withBuyer.party, "Aarti Vastralay");
    assert.equal(withBuyer.gstin, "09IXCPS4067N1ZK");
    assert.deepEqual(withBuyer.lines.at(-1), {
      ledger: "Aarti Vastralay",
      amount: "40068.00",
      side: "Dr",
      is_party: true,
    });

    const swappedToSeller = applyPartySelection(withBuyer, voucher, "M/S RADHEY KISHAN TRADERS");
    assert.equal(swappedToSeller.party, "M/S RADHEY KISHAN TRADERS");
    assert.equal(swappedToSeller.gstin, "09CXJPK6859F1ZW");
    assert.equal(swappedToSeller.lines.filter((line) => line.is_party).length, 1);
    assert.equal(swappedToSeller.lines.at(-1)?.ledger, "M/S RADHEY KISHAN TRADERS");
  });

  it("updates seller and buyer independently while syncing party for the active voucher role", () => {
    const voucher = {
      seller_name: "M/S RADHEY KISHAN TRADERS",
      seller_gstin: "09CXJPK6859F1ZW",
      buyer_name: "Aarti Vastralay",
      buyer_gstin: "09IXCPS4067N1ZK",
      total: "40068.00",
    };
    const salesEdit = {
      index: 1,
      voucher_type: "Sales",
      date: "2026-11-23",
      reference: "637",
      narration: "Sales invoice 637",
      party: "Aarti Vastralay",
      seller_name: "M/S RADHEY KISHAN TRADERS",
      buyer_name: "Aarti Vastralay",
      supplier_reference: null,
      gstin: "09IXCPS4067N1ZK",
      place_of_supply: "",
      invoice_total: "40068.00",
      lines: [
        { ledger: "Sales Account", amount: "38160.00", side: "Cr" as const, is_party: false },
        { ledger: "Aarti Vastralay", amount: "40068.00", side: "Dr" as const, is_party: true },
      ],
      inventory: [],
    };

    // On Sales, changing seller updates seller_name only (party stays the Buyer).
    const salesSellerUpdated = applySellerBuyerSelection(salesEdit, voucher, "seller", "TEZAS GARMENTS");
    assert.equal(salesSellerUpdated.seller_name, "TEZAS GARMENTS");
    assert.equal(salesSellerUpdated.buyer_name, "Aarti Vastralay");
    assert.equal(salesSellerUpdated.party, "Aarti Vastralay");
    assert.equal(salesSellerUpdated.gstin, "09IXCPS4067N1ZK");

    // On Sales, changing buyer updates buyer_name AND party/gstin/party line.
    const salesBuyerUpdated = applySellerBuyerSelection(salesSellerUpdated, voucher, "buyer", "NEW BUYER LEDGER");
    assert.equal(salesBuyerUpdated.buyer_name, "NEW BUYER LEDGER");
    assert.equal(salesBuyerUpdated.seller_name, "TEZAS GARMENTS");
    assert.equal(salesBuyerUpdated.party, "NEW BUYER LEDGER");
    assert.equal(salesBuyerUpdated.lines.at(-1)?.ledger, "NEW BUYER LEDGER");

    // On Purchase, changing buyer updates buyer_name only, while changing seller updates party.
    const purchaseEdit = {
      ...salesEdit,
      voucher_type: "Purchase",
      party: "M/S RADHEY KISHAN TRADERS",
      gstin: "09CXJPK6859F1ZW",
      lines: [
        { ledger: "Purchase Account", amount: "38160.00", side: "Dr" as const, is_party: false },
        { ledger: "M/S RADHEY KISHAN TRADERS", amount: "40068.00", side: "Cr" as const, is_party: true },
      ],
    };
    const purchaseBuyerUpdated = applySellerBuyerSelection(purchaseEdit, voucher, "buyer", "MY COMPANY LEDGER");
    assert.equal(purchaseBuyerUpdated.buyer_name, "MY COMPANY LEDGER");
    assert.equal(purchaseBuyerUpdated.party, "M/S RADHEY KISHAN TRADERS");

    const purchaseSellerUpdated = applySellerBuyerSelection(purchaseBuyerUpdated, voucher, "seller", "NEW SUPPLIER LEDGER");
    assert.equal(purchaseSellerUpdated.seller_name, "NEW SUPPLIER LEDGER");
    assert.equal(purchaseSellerUpdated.buyer_name, "MY COMPANY LEDGER");
    assert.equal(purchaseSellerUpdated.party, "NEW SUPPLIER LEDGER");
    assert.equal(purchaseSellerUpdated.lines.at(-1)?.ledger, "NEW SUPPLIER LEDGER");
  });
});
