import assert from "node:assert/strict";
import { describe, it } from "node:test";

import { countJobs } from "../features/sync/job-stats.ts";

describe("countJobs", () => {
  it("counts in-flight statuses as pending and keeps UNCERTAIN separate from FAILED", () => {
    const stats = countJobs([
      { status: "QUEUED" },
      { status: "SENT" },
      { status: "ACCEPTED" },
      { status: "SUCCEEDED" },
      { status: "SUCCEEDED" },
      { status: "FAILED" },
      { status: "UNCERTAIN" },
    ]);
    assert.deepEqual(stats, { pending: 3, succeeded: 2, failed: 1, uncertain: 1, total: 7 });
  });

  it("handles an empty list", () => {
    assert.deepEqual(countJobs([]), { pending: 0, succeeded: 0, failed: 0, uncertain: 0, total: 0 });
  });
});
