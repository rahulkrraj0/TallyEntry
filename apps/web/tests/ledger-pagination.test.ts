import assert from "node:assert/strict";
import { describe, it } from "node:test";

import { LEDGER_PAGE_SIZE, paginateLatestRows } from "../features/accounting/ledger-pagination.ts";

describe("ledger statement pagination", () => {
  it("shows the latest 30 transactions first and pages to older transactions", () => {
    const transactions = Array.from({ length: 75 }, (_, index) => index);
    const latest = paginateLatestRows(transactions, 0);

    assert.equal(LEDGER_PAGE_SIZE, 30);
    assert.deepEqual(latest.rows, transactions.slice(45));
    assert.equal(latest.hasOlder, true);
    assert.equal(latest.hasNewer, false);

    const older = paginateLatestRows(transactions, 1);
    assert.deepEqual(older.rows, transactions.slice(15, 45));
    assert.equal(older.hasOlder, true);
    assert.equal(older.hasNewer, true);

    const oldest = paginateLatestRows(transactions, 2);
    assert.deepEqual(oldest.rows, transactions.slice(0, 15));
    assert.equal(oldest.hasOlder, false);
    assert.equal(oldest.hasNewer, true);
  });

  it("keeps all rows visible when there are 30 or fewer and clamps an old page", () => {
    const transactions = Array.from({ length: 12 }, (_, index) => index);
    assert.deepEqual(paginateLatestRows(transactions, 0).rows, transactions);
    assert.deepEqual(paginateLatestRows(transactions, 3).rows, transactions);
  });
});
