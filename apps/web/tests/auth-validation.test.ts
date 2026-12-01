import assert from "node:assert/strict";
import { describe, it } from "node:test";

import {
  forgotPasswordSchema,
  isAuthPath,
  loginSchema,
  passwordProblem,
  registerSchema,
  resetPasswordSchema,
  safeNextPath,
} from "../lib/auth/validation.ts";

const good = {
  full_name: "Asha Rao",
  organization_name: "ABC Traders",
  email: "Asha@Example.com",
  contact_phone: "9876543210",
  password: "Valid-Passw0rd",
  confirm_password: "Valid-Passw0rd",
};

describe("passwordProblem (mirrors the backend)", () => {
  it("accepts and rejects the same passwords as the API tests", () => {
    assert.equal(passwordProblem("Valid-Passw0rd"), null);
    for (const bad of ["short1A", "alllowercase123", "ALLUPPERCASE123", "NoDigitsHereAtAll", "a".repeat(200)]) {
      assert.notEqual(passwordProblem(bad), null, bad);
    }
  });
});

describe("form schemas", () => {
  it("register lowercases and trims the email and accepts valid input", () => {
    const parsed = registerSchema.parse({ ...good, email: "  Asha@Example.com " });
    assert.equal(parsed.email, "asha@example.com");
  });

  it("accepts an optional referral code and trims it", () => {
    assert.equal(registerSchema.parse({ ...good }).referral_code, undefined);
    assert.equal(registerSchema.parse({ ...good, referral_code: "" }).referral_code, undefined);
    assert.equal(registerSchema.parse({ ...good, referral_code: "   " }).referral_code, undefined);
    assert.equal(registerSchema.parse({ ...good, referral_code: "  ab12Cd " }).referral_code, "ab12Cd");
    for (const invalid of ["abc12", "abcdefg", "ab-123", "ÄBC123"]) {
      assert.equal(registerSchema.safeParse({ ...good, referral_code: invalid }).success, false, invalid);
    }
  });

  it("register rejects mismatched confirmation on the confirm field", () => {
    const result = registerSchema.safeParse({ ...good, confirm_password: "Different-Passw0rd" });
    assert.equal(result.success, false);
    assert.deepEqual(result.error?.issues[0]?.path, ["confirm_password"]);
  });

  it("register rejects weak passwords and bad emails", () => {
    assert.equal(registerSchema.safeParse({ ...good, password: "weak", confirm_password: "weak" }).success, false);
    assert.equal(registerSchema.safeParse({ ...good, email: "nope" }).success, false);
    const withoutPhone = Object.fromEntries(Object.entries(good).filter(([key]) => key !== "contact_phone"));
    assert.equal(registerSchema.safeParse(withoutPhone).success, false);
    assert.equal(registerSchema.safeParse({ ...good, contact_phone: "" }).success, false);
  });

  it("login does not enforce strength rules", () => {
    assert.equal(loginSchema.safeParse({ email: "a@b.co", password: "old" }).success, true);
    assert.equal(loginSchema.safeParse({ email: "a@b.co", password: "" }).success, false);
  });

  it("forgot and reset validate", () => {
    assert.equal(forgotPasswordSchema.safeParse({ email: "x" }).success, false);
    assert.equal(forgotPasswordSchema.safeParse({ email: "x@y.co" }).success, true);
    assert.equal(resetPasswordSchema.safeParse({ password: "Valid-Passw0rd", confirm_password: "Valid-Passw0rd" }).success, true);
    assert.equal(resetPasswordSchema.safeParse({ password: "Valid-Passw0rd", confirm_password: "x" }).success, false);
  });
});

describe("safeNextPath", () => {
  it("allows same-site paths and keeps their query", () => {
    assert.equal(safeNextPath("/masters/ledgers"), "/masters/ledgers");
    assert.equal(safeNextPath("/reports/daybook?from=2026-04-01"), "/reports/daybook?from=2026-04-01");
  });

  it("blocks open redirects and falls back", () => {
    for (const bad of ["https://evil.example", "//evil.example", "/\\evil.example", "javascript:alert(1)", "", null, undefined]) {
      assert.equal(safeNextPath(bad), "/dashboard", String(bad));
    }
  });

  it("never sends the user back to an auth page", () => {
    assert.equal(safeNextPath("/login"), "/dashboard");
    assert.equal(safeNextPath("/reset-password?token=x"), "/dashboard");
  });

  it("uses the dashboard after sign-in when no return destination is set", () => {
    assert.equal(safeNextPath(null), "/dashboard");
  });
});

describe("isAuthPath", () => {
  it("matches only auth routes", () => {
    assert.equal(isAuthPath("/login"), true);
    assert.equal(isAuthPath("/reset-password"), true);
    assert.equal(isAuthPath("/dashboard"), false);
    assert.equal(isAuthPath("/loginx"), false);
  });
});
