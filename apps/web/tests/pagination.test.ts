import assert from "node:assert/strict";
import { describe, it } from "node:test";

import { DEFAULT_PAGE_SIZE, getPageNumbers, paginateRows } from "../components/ui/pagination-math.ts";

describe("pagination math", () => {
  it("defaults to 50 items per page", () => {
    assert.equal(DEFAULT_PAGE_SIZE, 50);
  });

  it("shows all page numbers when there are 7 or fewer pages", () => {
    assert.deepEqual(getPageNumbers(1, 1), [1]);
    assert.deepEqual(getPageNumbers(2, 4), [1, 2, 3, 4]);
    assert.deepEqual(getPageNumbers(5, 7), [1, 2, 3, 4, 5, 6, 7]);
  });

  it("collapses long page ranges with ellipsis", () => {
    assert.deepEqual(getPageNumbers(1, 10), [1, 2, 3, 4, "ellipsis", 10]);
    assert.deepEqual(getPageNumbers(5, 10), [1, "ellipsis", 4, 5, 6, "ellipsis", 10]);
    assert.deepEqual(getPageNumbers(10, 10), [1, "ellipsis", 7, 8, 9, 10]);
  });

  it("slices at most 50 rows and clamps out-of-range pages", () => {
    const rows = Array.from({ length: 123 }, (_, i) => i + 1);
    const p1 = paginateRows(rows, 1);
    assert.equal(p1.totalPages, 3);
    assert.equal(p1.rows.length, 50);
    assert.equal(p1.rows[0], 1);
    assert.equal(p1.rows[49], 50);

    const p2 = paginateRows(rows, 2);
    assert.equal(p2.rows.length, 50);
    assert.equal(p2.rows[0], 51);
    assert.equal(p2.rows[49], 100);

    const p3 = paginateRows(rows, 99);
    assert.equal(p3.page, 3);
    assert.equal(p3.rows.length, 23);
    assert.equal(p3.rows[0], 101);
    assert.equal(p3.rows[22], 123);

    const capped = paginateRows(rows, 1, 200);
    assert.equal(capped.pageSize, 50);
    assert.equal(capped.rows.length, 50);
  });
});
