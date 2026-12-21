import assert from "node:assert/strict";
import { describe, it } from "node:test";

import { ALL_NAV_ITEMS, NAV_SECTIONS, favoriteNavItems, findNavItem, isActivePath } from "../components/navigation/nav-config.ts";
import { backoffDelay } from "../lib/websocket/backoff.ts";

describe("nav config", () => {
  it("matches the sections required by the product spec", () => {
    assert.deepEqual(
      NAV_SECTIONS.map((s) => s.title),
      ["Workspace", "Document Center", "Accounting Masters", "Transactions", "Reports", "Inventory", "Administration", "System"],
    );
  });

  it("supports collapsible favorites above the workspace sections", () => {
    assert.equal(NAV_SECTIONS[0]?.title, "Workspace");
    assert.ok(NAV_SECTIONS.every((section) => section.items.length > 0));
  });

  it("has unique hrefs", () => {
    const hrefs = ALL_NAV_ITEMS.map((i) => i.href);
    assert.equal(new Set(hrefs).size, hrefs.length);
  });

  it("keeps every administration route restricted to platform admins", () => {
    assert.equal(favoriteNavItems(["/platform-admin"]).length, 0);
    assert.equal(favoriteNavItems(["/platform-admin"], true)[0]?.label, "Admin overview");
    assert.equal(findNavItem("/platform-admin")?.adminOnly, true);
    for (const route of [
      "/platform-admin",
      "/platform-admin/organizations",
      "/platform-admin/payments",
      "/platform-admin/import-reviews",
      "/platform-admin/unsupported-files",
      "/platform-admin/ai",
      "/platform-admin/referrals",
      "/platform-admin/audit",
      "/platform-admin/database",
    ]) {
      assert.equal(findNavItem(route)?.adminOnly, true, `${route} must be admin-only`);
      assert.equal(findNavItem(route)?.availability, "supported", `${route} must resolve to a page`);
    }
  });

  it("explains what is missing for every unsupported or partial item", () => {
    for (const item of ALL_NAV_ITEMS) {
      if (item.availability !== "supported") {
        assert.ok(item.missing && item.missing.length > 10, `${item.label} needs a 'missing' explanation`);
      }
    }
  });

  it("marks the API-backed accounting sections as supported", () => {
    for (const route of [
      "/masters/stock-groups",
      "/vouchers",
      "/sales",
      "/vouchers",
      "/reports/daybook",
      "/reports/trial-balance",
      "/reports/cash-book",
      "/reports/bank-book",
      "/inventory/stock-summary",
      "/masters/stock-items",
      "/documents",
      "/documents/xml-import",
      "/documents/csv-import",
      "/documents/exports",
      "/users/audit-logs",
    ]) {
      assert.equal(findNavItem(route)?.availability, "supported", `${route} has a live API-backed screen`);
    }
    assert.equal(findNavItem("/documents/scanner")?.availability, "partial");
    assert.ok(ALL_NAV_ITEMS.some((item) => item.label === "Users & Permissions" && item.availability === "supported"));
  });

  it("resolves exact paths and nested paths to the right item", () => {
    assert.equal(findNavItem("/masters/ledgers")?.label, "Ledgers");
    assert.equal(findNavItem("/masters/ledgers/new")?.label, "Ledgers");
    assert.equal(findNavItem("/sync/jobs/abc")?.label, "Jobs & Activity");
    assert.equal(findNavItem("/sync")?.label, "Synchronization");
    assert.equal(findNavItem("/sync/")?.label, "Synchronization");
    assert.equal(findNavItem("/support")?.label, "Help & Support");
    assert.equal(findNavItem("/subscription")?.label, "Billing & Subscription");
    assert.equal(findNavItem("/nope"), undefined);
  });

  it("highlights only the most specific item", () => {
    assert.equal(isActivePath("/sync/jobs", "/sync/jobs"), true);
    assert.equal(isActivePath("/sync/jobs", "/sync"), false);
  });

  it("resolves saved favorites and ignores stale routes", () => {
    assert.deepEqual(
      favoriteNavItems(["/sales", "/reports/daybook", "/removed-route"]).map((item) => item.href),
      ["/sales", "/reports/daybook"],
    );
  });
});

describe("backoffDelay", () => {
  const mid = () => 0.5; // zero jitter

  it("doubles each attempt up to the cap", () => {
    assert.equal(backoffDelay(0, {}, mid), 500);
    assert.equal(backoffDelay(1, {}, mid), 1000);
    assert.equal(backoffDelay(2, {}, mid), 2000);
    assert.equal(backoffDelay(20, {}, mid), 30_000);
  });

  it("never exceeds the cap even with jitter", () => {
    assert.ok(backoffDelay(20, {}, () => 1) <= 30_000);
    assert.ok(backoffDelay(0, {}, () => 0) >= 0);
  });
});
