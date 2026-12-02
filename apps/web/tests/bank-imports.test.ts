import assert from "node:assert/strict";
import { describe, it } from "node:test";

import { ApiError } from "../lib/api/errors.ts";
import {
  approvableIds,
  autoLedgerAssignments,
  fallbackCounterLedger,
  groupForLedger,
  groupTransactions,
  isBankLedgerSaved,
  isBusy,
  isLocked,
  postableCount,
  postingLabel,
  problemsFrom,
  resolveSuggestedLedger,
  shouldAutoAssignSuggestion,
  statementProblems,
  suggestLedgerFromNarration,
  unavailableServerLedgerSuggestion,
} from "../features/bank-imports/logic.ts";
import { importDetailSchema, type Transaction } from "../features/bank-imports/schemas.ts";
import type { Ledger } from "../features/ledgers/normalize.ts";

const row = (over: Partial<Transaction> = {}): Transaction => ({
  id: "t1", seq: 1, date: "2026-04-01", narration: "UPI", debit: "200.00", credit: "0.00", running_balance: "800.00",
  ledger_name: "Suspense", review_status: "PENDING", confidence_status: "needs_review", extraction_notes: [], issues: [],
  posting: { status: "NOT_POSTED" }, ...over,
});
const detail = (rows: ReturnType<typeof row>[], status = "READY") =>
  importDetailSchema.parse({
    id: "i1", company_id: "c1", source_filename: "s.pdf", detected_bank: "HDFC", bank_label: "HDFC Bank", bank_ledger_name: null,
    status, error: null, opening_balance: "1000.00", closing_balance: "800.00", warnings: [], created_at: "2026-04-01T00:00:00Z",
    counts: { total: rows.length }, transactions: rows, balance_check: null,
  });

describe("bank import logic", () => {
  it("matches narration to an available ledger using the longest shared 3-5 character sequence", () => {
    assert.equal(
      suggestLedgerFromNarration(
        "BY TRANSFER UPI PHONEPE 123",
        ["PhonePe Expenses", "Office Rent", "HDFC Bank"],
        "HDFC Bank",
      ),
      "PhonePe Expenses",
    );
  });

  it("chooses the next best narration ledger when the strongest match is the bank ledger", () => {
    assert.equal(
      suggestLedgerFromNarration(
        "HDFC BANK PHONEPE TRANSFER",
        ["HDFC Bank", "PhonePe Expenses", "Office Rent"],
        "HDFC Bank",
      ),
      "PhonePe Expenses",
    );
  });

  it("matches alphabetic sequences from 3 to 5 characters but ignores shorter ones", () => {
    assert.equal(suggestLedgerFromNarration("ABC", ["ABC"]), "ABC");
    assert.equal(suggestLedgerFromNarration("AB", ["AB"]), null);
  });

  it("matches numeric sequences only when six digits are shared", () => {
    assert.equal(suggestLedgerFromNarration("payment 123456", ["Vendor 123456"]), "Vendor 123456");
    assert.equal(suggestLedgerFromNarration("payment 12345", ["Vendor 12345"]), null);
  });

  it("leaves ambiguous narration matches for the user to choose", () => {
    assert.equal(
      suggestLedgerFromNarration("OFFICE PAYMENT", ["Office Rent", "Office Supplies"]),
      null,
    );
  });

  it("uses a saved historical suggestion when Tally is offline, but validates it against a live ledger list", () => {
    assert.equal(resolveSuggestedLedger("UPI transfer", [], "", "Krishna", true, false), "Krishna");
    assert.equal(resolveSuggestedLedger("UPI transfer", [], "", "Krishna", false, false), null);
    assert.equal(resolveSuggestedLedger("UPI transfer", ["Krishna"], "", "Krishna", false, false), "Krishna");
    assert.equal(resolveSuggestedLedger("UPI transfer", [], "", "Krishna", true, true), null);
  });

  it("keeps a historical suggestion visible when that ledger is missing from the selected Tally company", () => {
    assert.equal(unavailableServerLedgerSuggestion("Old Vendor", ["Office Rent"], "", false), "Old Vendor");
    assert.equal(unavailableServerLedgerSuggestion("Office Rent", ["Office Rent"], "", false), null);
    assert.equal(unavailableServerLedgerSuggestion("HDFC Bank", [], "HDFC Bank", false), null);
    assert.equal(unavailableServerLedgerSuggestion("Suspense", [], "", false), null);
    assert.equal(unavailableServerLedgerSuggestion("Old Vendor", [], "", true), null);
  });

  it("looks up the selected Tally ledger group and updates it with the ledger selection", () => {
    const ledgers: Pick<Ledger, "name" | "parentGroup">[] = [
      { name: "PHONEPEL", parentGroup: "Indirect Expenses" },
      { name: "Shailendra", parentGroup: "Sundry Creditors" },
    ];
    assert.equal(groupForLedger(ledgers, " phonepel "), "Indirect Expenses");
    assert.equal(groupForLedger(ledgers, "Shailendra"), "Sundry Creditors");
    assert.equal(groupForLedger(ledgers, "Unknown"), null);
  });

  it("parses the API shape and keeps money as strings", () => {
    const d = detail([row()]);
    assert.equal(d.transactions[0]!.debit, "200.00");
    assert.equal(typeof d.transactions[0]!.debit, "string");
  });

  it("locks posted, in-flight and uncertain rows but frees failed and unposted ones", () => {
    for (const s of ["QUEUED", "SENT", "ACCEPTED", "UNCERTAIN", "SUCCEEDED"]) assert.equal(isLocked({ posting: { status: s } }), true, s);
    for (const s of ["NOT_POSTED", "FAILED"]) assert.equal(isLocked({ posting: { status: s } }), false, s);
  });

  it("auto-assigns suggestions for pending or approved Suspense rows, but never skipped or locked rows", () => {
    const pending = row();
    const approved = row({ review_status: "APPROVED" });
    const skipped = row({ review_status: "SKIPPED" });
    const locked = row({ posting: { status: "SUCCEEDED" } });

    assert.equal(shouldAutoAssignSuggestion(pending, "Suspense", "Krishna"), true);
    assert.equal(shouldAutoAssignSuggestion(approved, "Suspense", "Krishna"), true);
    assert.equal(shouldAutoAssignSuggestion(skipped, "Suspense", "Krishna"), false);
    assert.equal(shouldAutoAssignSuggestion(locked, "Suspense", "Krishna"), false);
    assert.equal(shouldAutoAssignSuggestion(pending, "Office Rent", "Krishna"), false);
    assert.equal(shouldAutoAssignSuggestion(pending, "Suspense", null), false);
  });

  it("builds one auto-assignment batch from safe, resolvable Suspense suggestions", () => {
    const assignments = autoLedgerAssignments(
      [
        row({ id: "pending", suggested_ledger_name: "Krishna" }),
        row({ id: "approved", review_status: "APPROVED", suggested_ledger_name: "Office Rent" }),
        row({ id: "skipped", review_status: "SKIPPED", suggested_ledger_name: "Krishna" }),
        row({ id: "locked", posting: { status: "SENT" }, suggested_ledger_name: "Krishna" }),
        row({ id: "conflicted", rule_conflict: true, suggested_ledger_name: "Krishna" }),
        row({ id: "already-assigned", ledger_name: "Office Rent", suggested_ledger_name: "Krishna" }),
        row({ id: "unknown-ledger", suggested_ledger_name: "Unavailable" }),
        row({ id: "no-suggestion", suggested_ledger_name: null }),
      ],
      ["Krishna", "Office Rent"],
      "HDFC Bank",
      false,
    );

    assert.deepEqual(assignments, [
      { transaction_id: "pending", ledger_name: "Krishna" },
      { transaction_id: "approved", ledger_name: "Office Rent" },
    ]);
  });

  it("polls while extracting or while any voucher is in flight, and stops once everything is settled", () => {
    assert.equal(isBusy(detail([], "PROCESSING")), true);
    assert.equal(isBusy(detail([row({ posting: { status: "SENT" } })])), true);
    assert.equal(isBusy(detail([row({ posting: { status: "UNCERTAIN" } }), row({ id: "t2", posting: { status: "SUCCEEDED" } })])), false);
  });

  it("one-click approve only covers pending rows with no blocking issue that are not posted", () => {
    const d = detail([
      row({ id: "ok" }),
      row({ id: "bad", issues: ["Date is missing"] }),
      row({ id: "done", review_status: "APPROVED" }),
      row({ id: "posted", posting: { status: "SUCCEEDED" } }),
    ]);
    assert.deepEqual(approvableIds(d), ["ok"]);
  });

  it("counts what a Post would send: approved and not locked (a failed row is retried)", () => {
    const d = detail([
      row({ id: "a", review_status: "APPROVED" }),
      row({ id: "b", review_status: "APPROVED", posting: { status: "FAILED" } }),
      row({ id: "c", review_status: "APPROVED", posting: { status: "UNCERTAIN" } }),
      row({ id: "d", review_status: "SKIPPED" }),
    ]);
    assert.equal(postableCount(d), 2);
  });

  it("groups posted, failed, Suspense, needs-changes, and open rows separately", () => {
    const groups = groupTransactions(detail([
      row({ id: "open", ledger_name: "Rent" }),
      row({ id: "suspense", ledger_name: " Suspense " }),
      row({ id: "needs-changes", ledger_name: "Rent", issues: ["Date is missing"] }),
      row({ id: "failed", posting: { status: "FAILED" }, issues: ["Date is missing"] }),
      row({ id: "posted", posting: { status: "SUCCEEDED" } }),
    ]).transactions);

    assert.deepEqual(groups.review.map((t) => t.id), ["open"]);
    assert.deepEqual(groups.suspense.map((t) => t.id), ["suspense"]);
    assert.deepEqual(groups.needsChanges.map((t) => t.id), ["needs-changes"]);
    assert.deepEqual(groups.failed.map((t) => t.id), ["failed"]);
    assert.deepEqual(groups.posted.map((t) => t.id), ["posted"]);
    assert.equal(
      Object.values(groups).flat().length,
      5,
      "each transaction should appear in exactly one group",
    );
  });

  it("moves an optimistically reassigned row out of the Suspense group", () => {
    const transactions = detail([
      row({ id: "suspense", ledger_name: "Suspense" }),
    ]).transactions;

    const groups = groupTransactions(transactions, { suspense: "Office Expenses" });

    assert.deepEqual(groups.suspense, []);
    assert.deepEqual(groups.review.map((transaction) => transaction.id), ["suspense"]);
  });

  it("requires the selected bank ledger to be saved before posting", () => {
    assert.equal(isBankLedgerSaved("HDFC Bank", null), false);
    assert.equal(isBankLedgerSaved("HDFC Bank ", "HDFC Bank"), true);
    assert.equal(isBankLedgerSaved("HDFC Bank", "hdfc bank "), true);
    assert.equal(isBankLedgerSaved("Other Bank", "HDFC Bank"), false);
  });

  it("falls back to the first specific counter-ledger and never selects the bank ledger", () => {
    assert.equal(fallbackCounterLedger(["HDFC Bank", "Office Rent", "Suspense"], "hdfc bank"), "Office Rent");
    assert.equal(fallbackCounterLedger(["HDFC Bank", "Suspense"], "HDFC Bank"), "Suspense");
    assert.equal(fallbackCounterLedger(["HDFC Bank"], "HDFC Bank"), null);
  });

  it("reads the row-level problems out of a refused post and ignores junk", () => {
    const err = new ApiError("The import cannot be posted yet", 422, "validation", {
      detail: "x", problems: [{ seq: 2, code: "LEDGER_UNKNOWN", message: "Ledger 'X' does not exist" }, { code: "BALANCE_UNVERIFIABLE", message: "cannot cross-check" }, "junk", { seq: 3 }],
    });
    assert.deepEqual(problemsFrom(err), [
      { seq: 2, code: "LEDGER_UNKNOWN", message: "Ledger 'X' does not exist" },
      { seq: null, code: "BALANCE_UNVERIFIABLE", message: "cannot cross-check" },
    ]);
    assert.deepEqual(problemsFrom(new Error("boom")), []);
    assert.deepEqual(problemsFrom(new ApiError("m", 500, "server", null)), []);
  });

  it("collects every row validation, posting and balance error in one list without truncation", () => {
    const rows = Array.from({ length: 20 }, (_, i) =>
      row({
        id: `row-${i + 1}`,
        seq: i + 1,
        issues: [`Validation issue ${i + 1}`],
        posting: { status: "FAILED", error: `Posting issue ${i + 1}` },
      }),
    );
    const d = detail(rows);
    d.balance_check = {
      verifiable: true,
      ok: false,
      rows_checked: 20,
      mismatches: [{ seq: 20, expected: "100.00", reported: "90.00" }],
    };

    const result = statementProblems(
      d,
      [{ seq: 20, code: "LEDGER_UNKNOWN", message: "Ledger is missing" }],
      "Posting was refused",
    );

    assert.equal(result.length, 43);
    assert.equal(result[0]!.message, "Validation issue 1");
    assert.equal(result[1]!.message, "Posting issue 1");
    assert.ok(result.some((problem) => problem.seq === 20 && problem.category === "Balance"));
    assert.ok(result.some((problem) => problem.message === "Ledger is missing"));
    assert.ok(result.some((problem) => problem.seq === null && problem.message === "Posting was refused"));
  });

  it("never tells the user to repost an unconfirmed voucher", () => {
    assert.match(postingLabel("UNCERTAIN").text, /do not repost/i);
    assert.equal(postingLabel("UNCERTAIN").tone, "warning");
    assert.equal(postingLabel("FAILED").tone, "destructive");
  });
});
