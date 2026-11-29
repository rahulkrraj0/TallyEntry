import assert from "node:assert/strict";
import { describe, it } from "node:test";

import { explainJobError } from "../features/sync/job-explanation.ts";

describe("job error explanations", () => {
  it("explains that an unverified voucher edit was blocked before reaching Tally", () => {
    const result = explainJobError("VOUCHER_UPDATE_DISABLED_UNVERIFIED");
    assert.match(result.title, /temporarily disabled/);
    assert.match(result.guidance, /No update was sent to Tally/);
  });

  it("explains a duplicate-producing Tally update and warns against retrying", () => {
    const result = explainJobError("[manualreview] TALLY_UPDATE_CREATED_DUPLICATE: Tally created 1 voucher");
    assert.match(result.title, /duplicate/);
    assert.match(result.guidance, /did not delete anything/);
    assert.match(result.guidance, /do not retry/);
  });

  it("explains that subsequent edits were blocked without being sent", () => {
    const result = explainJobError("[manualreview] VOUCHER_UPDATE_BLOCKED_AFTER_DUPLICATE");
    assert.match(result.title, /blocked/);
    assert.match(result.guidance, /without sending it to Tally/);
  });

  it("clarifies that manual resolution changes job history, not Tally", () => {
    const result = explainJobError("Outcome unknown: connector disconnected");
    assert.match(result.guidance, /does not change anything in Tally/);
  });
});
