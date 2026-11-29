import assert from "node:assert/strict";
import { describe, it } from "node:test";

import { createBody, ledgerFormSchema, normalizeAmount, updateBody } from "../features/ledgers/form-schema.ts";
import { describeShape, normalizeLedgers } from "../features/ledgers/normalize.ts";
import { formatAmount } from "../lib/utils/amount.ts";

describe("normalizeLedgers", () => {
  it("accepts a bare array and the wrapped shapes", () => {
    const item = { tally_id: "L1", name: "Cash", parent_group: "Cash-in-Hand", opening_balance: "1000.50" };
    for (const payload of [[item], { ledgers: [item] }, { items: [item] }, { data: [item] }]) {
      assert.deepEqual(normalizeLedgers(payload), {
        ledgers: [{ id: "L1", name: "Cash", parentGroup: "Cash-in-Hand", openingBalance: "1000.50" }],
        skipped: 0,
      });
    }
  });

  it("falls back to the name as id, accepts alternative spellings, and defaults the balance to 0", () => {
    const result = normalizeLedgers([{ ledger_name: "Sales", parent: "Sales Accounts" }, { guid: 7, name: "Bank" }]);
    assert.deepEqual(result?.ledgers, [
      { id: "Sales", name: "Sales", parentGroup: "Sales Accounts", openingBalance: "0" },
      { id: "7", name: "Bank", parentGroup: "", openingBalance: "0" },
    ]);
  });

  it("skips unusable items and rejects unknown shapes instead of guessing", () => {
    assert.equal(normalizeLedgers([{ name: "A" }, { nope: 1 }, "x", null])?.skipped, 3);
    assert.equal(normalizeLedgers({ ledger_list: [] }), null);
    assert.equal(normalizeLedgers("oops"), null);
    assert.equal(describeShape({ a: 1, b: 2 }), "an object with keys: a, b");
  });
});

describe("amounts", () => {
  it("formats with Indian grouping and never rounds", () => {
    assert.equal(formatAmount("1234567.5"), "12,34,567.50");
    assert.equal(formatAmount("999"), "999.00");
    assert.equal(formatAmount("-100000"), "-1,00,000.00");
    assert.equal(formatAmount("1000.1234"), "1,000.1234");
    assert.equal(formatAmount("0"), "0.00");
    assert.equal(formatAmount(""), "—");
    assert.equal(formatAmount("abc"), "abc");
    assert.equal(formatAmount("12345678901234567890.55"), "1,23,45,67,89,01,23,45,67,890.55");
  });

  it("normalizes equivalent amounts", () => {
    assert.equal(normalizeAmount("10"), normalizeAmount("10.00"));
    assert.equal(normalizeAmount("+010.0"), "10");
    assert.equal(normalizeAmount(""), "0");
    assert.equal(normalizeAmount("-0.00"), "0");
    assert.equal(normalizeAmount("-5.50"), "-5.5");
  });
});

describe("ledger form", () => {
  const base = { name: " Cash ", parent_group: "Cash-in-Hand ", opening_balance: "" };

  it("validates", () => {
    assert.equal(ledgerFormSchema.safeParse(base).success, true);
    assert.equal(ledgerFormSchema.safeParse({ ...base, name: " " }).success, false);
    assert.equal(ledgerFormSchema.safeParse({ ...base, opening_balance: "12.3.4" }).success, false);
    assert.equal(ledgerFormSchema.safeParse({ ...base, opening_balance: "1.23456" }).success, false);
    assert.equal(ledgerFormSchema.safeParse({ ...base, opening_balance: "-250.75" }).success, true);
  });

  it("builds a create body with a decimal string balance", () => {
    assert.deepEqual(createBody(base), { name: "Cash", parent_group: "Cash-in-Hand", opening_balance: "0" });
    assert.deepEqual(createBody({ ...base, opening_balance: "100.00" }), {
      name: "Cash",
      parent_group: "Cash-in-Hand",
      opening_balance: "100",
    });
  });

  it("sends only changed fields on update", () => {
    const original = { id: "L1", name: "Cash", parentGroup: "Cash-in-Hand", openingBalance: "100.00" };
    assert.deepEqual(updateBody(original, { name: "Cash", parent_group: "Cash-in-Hand", opening_balance: "100" }), {});
    assert.deepEqual(updateBody(original, { name: "Petty Cash", parent_group: "Cash-in-Hand", opening_balance: "250.5" }), {
      name: "Petty Cash",
      opening_balance: "250.5",
    });
  });
});

import { filterSortPage, groupsOf, PAGE_SIZE } from "../features/ledgers/list-state.ts";

describe("ledger list state", () => {
  const mk = (name: string, g: string, b: string) => ({ id: name, name, parentGroup: g, openingBalance: b });
  const data = [mk("Cash", "Cash-in-Hand", "500"), mk("Bank", "Bank Accounts", "12000.50"), mk("Acme", "Sundry Debtors", "-300"), mk("Zed", "Sundry Debtors", "0")];

  it("searches by name or group, filters by group, and sorts both ways", () => {
    const q = { search: "", group: "", sort: "name-asc" as const, page: 1 };
    assert.deepEqual(filterSortPage(data, q).rows.map((r) => r.name), ["Acme", "Bank", "Cash", "Zed"]);
    assert.deepEqual(filterSortPage(data, { ...q, sort: "name-desc" }).rows.map((r) => r.name), ["Zed", "Cash", "Bank", "Acme"]);
    assert.deepEqual(filterSortPage(data, { ...q, sort: "balance-desc" }).rows.map((r) => r.name), ["Bank", "Cash", "Zed", "Acme"]);
    assert.deepEqual(filterSortPage(data, { ...q, search: "debtors" }).rows.map((r) => r.name), ["Acme", "Zed"]);
    assert.deepEqual(filterSortPage(data, { ...q, group: "Bank Accounts" }).rows.map((r) => r.name), ["Bank"]);
    assert.deepEqual(groupsOf(data), ["Bank Accounts", "Cash-in-Hand", "Sundry Debtors"]);
  });

  it("paginates and clamps the page", () => {
    const many = Array.from({ length: PAGE_SIZE * 2 + 1 }, (_, i) => mk(`L${String(i).padStart(3, "0")}`, "G", "0"));
    const q = { search: "", group: "", sort: "name-asc" as const, page: 3 };
    const last = filterSortPage(many, q);
    assert.equal(last.pageCount, 3);
    assert.equal(last.rows.length, 1);
    assert.equal(filterSortPage(many, { ...q, page: 99 }).page, 3);
    assert.equal(filterSortPage([], q).pageCount, 1);
  });
});
