import assert from "node:assert/strict";
import { describe, it } from "node:test";

import { findTallyUnit } from "../features/documents/unit-matching.ts";

describe("invoice Tally unit matching", () => {
  it("does not treat an unrelated unit's original name as an existing selectable unit", () => {
    const units = [{ name: "jgfhjdfh", original_name: "Pcs" }];

    assert.equal(findTallyUnit(units, "Pcs"), undefined);
  });

  it("matches the actual Tally unit name case-insensitively", () => {
    const unit = { name: "Pieces", original_name: "Pcs" };

    assert.equal(findTallyUnit([unit], "pieces"), unit);
  });
});
