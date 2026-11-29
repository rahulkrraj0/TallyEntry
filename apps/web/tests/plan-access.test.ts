import assert from "node:assert/strict";
import { describe, it } from "node:test";

import { hasActivePlan } from "../features/billing/plan-access.ts";

describe("file upload plan access", () => {
  const now = Date.parse("2026-11-28T12:00:00Z");

  it("allows an active, unexpired subscription", () => {
    assert.equal(hasActivePlan("active", "2026-11-29T12:00:00Z", now), true);
  });

  it("denies missing, legacy, pending, expired, or invalid plans", () => {
    assert.equal(hasActivePlan(undefined, null, now), false);
    assert.equal(hasActivePlan("legacy", null, now), false);
    assert.equal(hasActivePlan("pending", null, now), false);
    assert.equal(hasActivePlan("active", "2026-11-28T11:59:59Z", now), false);
    assert.equal(hasActivePlan("active", "not-a-date", now), false);
  });
});
