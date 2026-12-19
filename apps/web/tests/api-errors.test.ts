import assert from "node:assert/strict";
import { describe, it } from "node:test";

import { ApiError, describeError, extractMessage, kindFromStatus, unexpectedFormatMessage } from "../lib/api/errors.ts";
import { NO_MUTATION_RETRY, queryRetryDelay, shouldRetryQuery } from "../lib/api/retry.ts";

describe("kindFromStatus", () => {
  it("maps the statuses the backend produces", () => {
    assert.equal(kindFromStatus(401), "unauthorized");
    assert.equal(kindFromStatus(403), "forbidden");
    assert.equal(kindFromStatus(404), "not_found");
    assert.equal(kindFromStatus(409), "conflict");
    assert.equal(kindFromStatus(422), "validation");
    assert.equal(kindFromStatus(502), "bad_gateway");
    assert.equal(kindFromStatus(503), "offline");
    assert.equal(kindFromStatus(504), "timeout");
    assert.equal(kindFromStatus(500), "server");
  });
});

describe("extractMessage", () => {
  it("reads FastAPI string detail", () => {
    assert.equal(extractMessage({ detail: "Connector is offline" }, "x"), "Connector is offline");
  });

  it("formats request validation errors", () => {
    const body = { detail: [{ loc: ["body", "name"], msg: "String should have at least 1 character" }] };
    assert.equal(extractMessage(body, "x"), "name: String should have at least 1 character");
  });

  it("reads the error of a FAILED ledger mutation (422 MutationResult body)", () => {
    const body = { job_id: "j1", status: "FAILED", result: null, error: "Ledger already exists" };
    assert.equal(extractMessage(body, "x"), "Ledger already exists");
  });

  it("falls back for unknown bodies", () => {
    assert.equal(extractMessage(null, "fallback"), "fallback");
    assert.equal(extractMessage("oops", "fallback"), "fallback");
    assert.equal(extractMessage({}, "fallback"), "fallback");
  });
});

describe("unexpectedFormatMessage", () => {
  it("identifies the failing endpoint and response fields", () => {
    assert.equal(
      unexpectedFormatMessage("GET", "/billing", ["status", "payments.0.status", "expires_at", "extra"]),
      "The server sent a response in an unexpected format for GET /billing (invalid response fields: status, payments.0.status, expires_at)",
    );
  });
});

describe("describeError", () => {
  it("explains an offline connector and a timeout differently", () => {
    const offline = new ApiError("x", 503, "offline");
    const aiMissing = new ApiError("No AI API key is configured. Add your own OpenRouter key.", 503, "offline");
    const timeout = new ApiError("x", 504, "timeout");
    assert.match(describeError(offline), /offline/i);
    assert.match(describeError(aiMissing), /No AI API key is configured/i);
    assert.match(describeError(timeout), /check the job status/i);
  });
});

describe("retry policy", () => {
  it("retries only transient failures, at most twice", () => {
    const network = new ApiError("n", 0, "network");
    const server = new ApiError("s", 500, "server");
    assert.equal(shouldRetryQuery(0, network), true);
    assert.equal(shouldRetryQuery(1, server), true);
    assert.equal(shouldRetryQuery(2, server), false);
  });

  it("never retries offline, timeout, auth or validation errors", () => {
    for (const [status, kind] of [
      [503, "offline"],
      [504, "timeout"],
      [401, "unauthorized"],
      [422, "validation"],
    ] as const) {
      assert.equal(shouldRetryQuery(0, new ApiError("e", status, kind)), false, kind);
    }
  });

  it("never auto-retries mutations", () => {
    assert.equal(NO_MUTATION_RETRY, false);
  });

  it("uses capped exponential delay", () => {
    assert.equal(queryRetryDelay(0), 1000);
    assert.equal(queryRetryDelay(1), 2000);
    assert.equal(queryRetryDelay(10), 8000);
  });
});
