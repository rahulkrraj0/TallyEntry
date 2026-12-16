import assert from "node:assert/strict";
import { describe, it } from "node:test";

import { validateSimpleUnitNames } from "../features/documents/unit-matching.ts";

describe("simple-unit creation validation", () => {
  it("allows blank original name for a new unit name not in Tally", () => {
    const units = [{ name: "jgfhjdfh", original_name: "jhh" }];
    assert.equal(
      validateSimpleUnitNames({ items: units, name: "Pcs", originalName: "" }),
      null,
    );
    assert.equal(
      validateSimpleUnitNames({ items: units, name: "Pcs", originalName: "Pieces" }),
      null,
    );
  });

  it("rejects original name equal to unit name or already used by another unit", () => {
    const units = [{ name: "jgfhjdfh", original_name: "jhh" }];
    assert.match(
      validateSimpleUnitNames({ items: units, name: "Pcs", originalName: "Pcs" }) ?? "",
      /cannot be the same as the unit Name/i,
    );
    assert.match(
      validateSimpleUnitNames({ items: units, name: "Pcs", originalName: "jhh" }) ?? "",
      /already used by unit "jgfhjdfh"/i,
    );
    assert.match(
      validateSimpleUnitNames({ items: units, name: "jhh", originalName: "" }) ?? "",
      /already used as Original name by unit "jgfhjdfh"/i,
    );
    assert.match(
      validateSimpleUnitNames({ items: units, name: "jgfhjdfh", originalName: "" }) ?? "",
      /already exists in Tally/i,
    );
  });
});
