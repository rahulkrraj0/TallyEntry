import { isApiError } from "../../lib/api/errors.ts";

import type { ImportDetail, Transaction } from "./schemas.ts";
import type { Ledger } from "../ledgers/normalize.ts";

/** Posting states in which a row is being (or has been) handled and must not be edited or posted again. */
export const LIVE_STATES = ["QUEUED", "SENT", "ACCEPTED", "UNCERTAIN", "SUCCEEDED"] as const;
const IN_FLIGHT = ["QUEUED", "SENT", "ACCEPTED"] as const;

export function isLocked(t: Pick<Transaction, "posting">): boolean {
  return (LIVE_STATES as readonly string[]).includes(t.posting.status);
}

export function shouldAutoAssignSuggestion(
  transaction: Pick<Transaction, "review_status" | "posting">,
  currentLedger: string,
  suggestedLedger: string | null,
): boolean {
  return Boolean(
    suggestedLedger &&
    transaction.review_status !== "SKIPPED" &&
    currentLedger.trim().toLocaleLowerCase() === "suspense" &&
    !isLocked(transaction),
  );
}

export function autoLedgerAssignments(
  transactions: Transaction[],
  ledgers: string[],
  bankLedger: string,
  ledgersUnavailable: boolean,
): Array<{ transaction_id: string; ledger_name: string }> {
  return transactions.flatMap((transaction) => {
    if (
      transaction.rule_conflict ||
      !shouldAutoAssignSuggestion(
        { review_status: transaction.review_status, posting: transaction.posting },
        transaction.ledger_name,
        "candidate",
      )
    ) return [];
    const suggestedLedger = resolveSuggestedLedger(
      transaction.narration,
      ledgers,
      bankLedger,
      transaction.suggested_ledger_name,
      ledgersUnavailable,
      false,
    );
    return suggestedLedger
      ? [{ transaction_id: transaction.id, ledger_name: suggestedLedger }]
      : [];
  });
}

/** Keep polling while extraction runs or vouchers are on their way to Tally. */
export function isBusy(d: Pick<ImportDetail, "status" | "transactions">): boolean {
  return d.status === "PROCESSING" || d.transactions.some((t) => (IN_FLIGHT as readonly string[]).includes(t.posting.status));
}

/** Rows a user can still approve in one click: pending, nothing blocking them, not already posted. */
export function approvableIds(d: Pick<ImportDetail, "transactions">): string[] {
  return d.transactions.filter((t) => t.review_status === "PENDING" && t.issues.length === 0 && !isLocked(t)).map((t) => t.id);
}

/** Approved rows that a Post would send now (never posted, or a definitive earlier failure). */
export function postableCount(d: Pick<ImportDetail, "transactions">): number {
  return d.transactions.filter((t) => t.review_status === "APPROVED" && !isLocked(t)).length;
}

export interface TransactionGroups {
  review: Transaction[];
  suspense: Transaction[];
  needsChanges: Transaction[];
  failed: Transaction[];
  posted: Transaction[];
}

export function groupTransactions(
  transactions: Transaction[],
  ledgerOverrides: Readonly<Record<string, string>> = {},
): TransactionGroups {
  const groups: TransactionGroups = {
    review: [],
    suspense: [],
    needsChanges: [],
    failed: [],
    posted: [],
  };

  for (const transaction of transactions) {
    const ledgerName = ledgerOverrides[transaction.id] ?? transaction.ledger_name;
    if (transaction.posting.status === "SUCCEEDED") {
      groups.posted.push(transaction);
    } else if (transaction.posting.status === "FAILED") {
      groups.failed.push(transaction);
    } else if (ledgerName.trim().toLocaleLowerCase() === "suspense") {
      groups.suspense.push(transaction);
    } else if (transaction.issues.length > 0) {
      groups.needsChanges.push(transaction);
    } else {
      groups.review.push(transaction);
    }
  }

  return groups;
}

/** A typed bank ledger is safe to post only after the API confirms it was saved on this import. */
export function isBankLedgerSaved(selectedName: string, savedName: string | null): boolean {
  return Boolean(savedName && selectedName.trim().toLocaleLowerCase() === savedName.trim().toLocaleLowerCase());
}

/** Pick a deterministic non-bank fallback, preferring a specific ledger over Suspense. */
export function fallbackCounterLedger(ledgers: string[], bankLedger: string): string | null {
  const bankKey = bankLedger.trim().toLocaleLowerCase();
  const eligible = ledgers.filter((name) => {
    const key = name.trim().toLocaleLowerCase();
    return key && key !== bankKey;
  });
  return eligible.find((name) => name.trim().toLocaleLowerCase() !== "suspense") ??
    eligible.find((name) => name.trim().toLocaleLowerCase() === "suspense") ??
    null;
}

/** Match letters with 3-5 character sequences and digits with six-digit sequences. */
export function suggestLedgerFromNarration(narration: string, ledgers: string[], bankLedger?: string): string | null {
  const narrationTokens = narration.toLocaleLowerCase().match(/[\p{L}]+|[\p{N}]+/gu) ?? [];
  const bankKey = bankLedger?.trim().toLocaleLowerCase();
  const ranked: Array<{ name: string; key: string; length: number; matches: number }> = [];

  for (const name of ledgers) {
    const key = name.trim().toLocaleLowerCase();
    if (!key || key === "suspense" || key === bankKey) continue;

    const ledgerTokens = name.toLocaleLowerCase().match(/[\p{L}]+|[\p{N}]+/gu) ?? [];
    let bestLength = 0;
    let matches = 0;
    for (const token of ledgerTokens) {
      const numeric = /^\p{N}+$/u.test(token);
      const lengths = numeric ? [6] : [3, 4, 5];
      const sameKindNarration = narrationTokens.filter((part) => /^\p{N}+$/u.test(part) === numeric);
      for (const length of lengths) {
        const grams = new Set<string>();
        for (let i = 0; i <= token.length - length; i++) grams.add(token.slice(i, i + length));
        const shared = [...grams].filter((gram) =>
          sameKindNarration.some((part) => part.includes(gram)),
        );
        if (shared.length) {
          if (length > bestLength) {
            bestLength = length;
            matches = shared.length;
          } else if (length === bestLength) {
            matches += shared.length;
          }
        }
      }
    }
    if (bestLength) ranked.push({ name, key, length: bestLength, matches });
  }

  ranked.sort((a, b) => b.length - a.length || b.matches - a.matches);
  const first = ranked[0];
  if (!first) return null;
  const second = ranked[1];
  if (second && first.length === second.length && first.matches === second.matches) return null;
  return first.name;
}

export function resolveSuggestedLedger(
  narration: string,
  ledgers: string[],
  bankLedger: string,
  serverSuggestion: string | null | undefined,
  ledgersUnavailable: boolean,
  ruleConflict: boolean,
): string | null {
  if (ruleConflict) return null;
  const narrationSuggestion = suggestLedgerFromNarration(narration, ledgers, bankLedger);
  if (narrationSuggestion) return narrationSuggestion;
  if (
    !serverSuggestion ||
    serverSuggestion.trim().toLocaleLowerCase() === "suspense" ||
    serverSuggestion.trim().toLocaleLowerCase() === bankLedger.trim().toLocaleLowerCase()
  ) return null;
  if (ledgersUnavailable || ledgers.some((name) => name.trim().toLocaleLowerCase() === serverSuggestion.trim().toLocaleLowerCase())) {
    return serverSuggestion;
  }
  return null;
}

export function unavailableServerLedgerSuggestion(
  serverSuggestion: string | null | undefined,
  ledgers: string[],
  bankLedger: string,
  ruleConflict: boolean,
): string | null {
  const suggestion = serverSuggestion?.trim();
  if (
    !suggestion ||
    ruleConflict ||
    suggestion.toLocaleLowerCase() === "suspense" ||
    suggestion.toLocaleLowerCase() === bankLedger.trim().toLocaleLowerCase() ||
    ledgers.some((name) => name.trim().toLocaleLowerCase() === suggestion.toLocaleLowerCase())
  ) return null;
  return suggestion;
}

export function groupForLedger(ledgers: Pick<Ledger, "name" | "parentGroup">[], ledgerName: string): string | null {
  const key = ledgerName.trim().toLocaleLowerCase();
  if (!key) return null;
  return ledgers.find((ledger) => ledger.name.trim().toLocaleLowerCase() === key)?.parentGroup || null;
}

export interface PostProblem {
  seq: number | null;
  code: string;
  message: string;
}

export interface StatementProblem {
  seq: number | null;
  category: "Validation" | "Posting" | "Balance";
  message: string;
}

/** The row-level problems the API lists when it refuses to post (HTTP 422 with `problems`). */
export function problemsFrom(error: unknown): PostProblem[] {
  if (!isApiError(error) || typeof error.body !== "object" || error.body === null) return [];
  const raw = (error.body as { problems?: unknown }).problems;
  if (!Array.isArray(raw)) return [];
  const out: PostProblem[] = [];
  for (const p of raw) {
    if (typeof p !== "object" || p === null) continue;
    const { seq, code, message } = p as Record<string, unknown>;
    if (typeof message !== "string") continue;
    out.push({ seq: typeof seq === "number" ? seq : null, code: typeof code === "string" ? code : "PROBLEM", message });
  }
  return out;
}

/** Collect all actionable row errors into one uncapped list for the statement view. */
export function statementProblems(
  detail: Pick<ImportDetail, "transactions" | "balance_check">,
  postProblems: PostProblem[] = [],
  postError?: string,
): StatementProblem[] {
  const out: StatementProblem[] = [];
  const seen = new Set<string>();
  const add = (problem: StatementProblem) => {
    const key = `${problem.seq ?? ""}\u0000${problem.category}\u0000${problem.message}`;
    if (!seen.has(key)) {
      seen.add(key);
      out.push(problem);
    }
  };

  for (const transaction of detail.transactions) {
    for (const message of transaction.issues) {
      add({ seq: transaction.seq, category: "Validation", message });
    }
    if (transaction.posting.error) {
      add({ seq: transaction.seq, category: "Posting", message: transaction.posting.error });
    }
  }

  for (const mismatch of detail.balance_check?.mismatches ?? []) {
    add({
      seq: mismatch.seq,
      category: "Balance",
      message: `Balance should be ${mismatch.expected}; statement shows ${mismatch.reported}.`,
    });
  }

  for (const problem of postProblems) {
    add({ seq: problem.seq, category: "Posting", message: problem.message });
  }
  if (postError) add({ seq: null, category: "Posting", message: postError });
  return out;
}

export type Tone = "neutral" | "success" | "warning" | "destructive" | "primary";

export function postingLabel(status: string): { text: string; tone: Tone } {
  switch (status) {
    case "SUCCEEDED":
      return { text: "Posted to Tally", tone: "success" };
    case "FAILED":
      return { text: "Failed, can retry", tone: "destructive" };
    case "UNCERTAIN":
      return { text: "Unconfirmed, do not repost", tone: "warning" };
    case "QUEUED":
    case "SENT":
    case "ACCEPTED":
      return { text: "Posting…", tone: "primary" };
    default:
      return { text: "Not posted", tone: "neutral" };
  }
}
