import assert from "node:assert/strict";
import { describe, it } from "node:test";

import { hasUploadAccess } from "../features/billing/plan-access.ts";

describe("file upload plan access", () => {
  const now = Date.parse("2026-11-28T12:00:00Z");

  it("allows an active, unexpired subscription", () => {
    assert.equal(hasUploadAccess("active", "2026-11-29T12:00:00Z", now), true);
  });

  it("allows an unexpired free trial", () => {
    assert.equal(hasUploadAccess("trial", "2026-11-29T12:00:00Z", now), true);
  });

  it("denies missing, legacy, pending, expired, or invalid plans", () => {
    assert.equal(hasUploadAccess(undefined, null, now), false);
    assert.equal(hasUploadAccess("legacy", null, now), false);
    assert.equal(hasUploadAccess("pending", null, now), false);
    assert.equal(hasUploadAccess("active", "2026-11-28T11:59:59Z", now), false);
    assert.equal(hasUploadAccess("trial", "2026-11-28T11:59:59Z", now), false);
    assert.equal(hasUploadAccess("active", "not-a-date", now), false);
  });
});
