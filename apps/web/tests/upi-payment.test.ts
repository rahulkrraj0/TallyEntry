import assert from "node:assert/strict";
import { describe, it } from "node:test";

import { SUBSCRIPTION_UPI_ID, SUBSCRIPTION_UPI_URI } from "../features/billing/upi-payment.ts";

describe("subscription UPI QR payload", () => {
  it("uses the supplied UPI ID and prefills the ₹1,100 amount", () => {
    const [scheme, query] = SUBSCRIPTION_UPI_URI.split("?");
    const params = new URLSearchParams(query);

    assert.equal(scheme, "upi://pay");
    assert.equal(params.get("pa"), "rahulkrraj0@axl");
    assert.equal(params.get("pa"), SUBSCRIPTION_UPI_ID);
    assert.equal(params.get("am"), "1100.00");
    assert.equal(params.get("cu"), "INR");
    assert.equal(SUBSCRIPTION_UPI_URI, "upi://pay?pa=rahulkrraj0%40axl&cu=INR&am=1100.00");
  });
});
