import { z } from "zod";

/** Mirrors services/api/app/domains/bank_imports/schemas.py. Money is always a decimal STRING. */
export const postingSchema = z.object({
  status: z.string(), // NOT_POSTED | QUEUED | SENT | ACCEPTED | SUCCEEDED | FAILED | UNCERTAIN
  job_id: z.string().nullable().optional(),
  error: z.string().nullable().optional(),
});

export const transactionSchema = z.object({
  id: z.string(),
  seq: z.number(),
  date: z.string().nullable(),
  raw_date: z.string().nullable().optional(),
  narration: z.string(),
  cheque_reference: z.string().nullable().optional(),
  voucher_type: z.string().nullable().optional(),
  debit: z.string(),
  credit: z.string(),
  running_balance: z.string().nullable(),
  ledger_name: z.string(),
  suggested_ledger_name: z.string().nullable().optional(),
  suggestion_match_count: z.number().optional(),
  matched_rule_keyword: z.string().nullable().optional(),
  rule_conflict: z.boolean().optional(),
  review_status: z.enum(["PENDING", "APPROVED", "SKIPPED"]),
  confidence_status: z.string(),
  extraction_notes: z.array(z.string()),
  issues: z.array(z.string()),
  posting: postingSchema,
});

export const balanceCheckSchema = z.object({
  verifiable: z.boolean(),
  ok: z.boolean(),
  rows_checked: z.number(),
  mismatches: z.array(z.object({ seq: z.number(), expected: z.string(), reported: z.string() })),
  expected_closing: z.string().nullable().optional(),
  reported_closing: z.string().nullable().optional(),
  note: z.string().nullable().optional(),
});

export const importSummarySchema = z.object({
  id: z.string(),
  company_id: z.string(),
  source_filename: z.string(),
  detected_bank: z.string().nullable(),
  bank_label: z.string().nullable(),
  bank_ledger_name: z.string().nullable(),
  status: z.enum(["PROCESSING", "READY", "FAILED"]),
  error: z.string().nullable(),
  opening_balance: z.string().nullable(),
  closing_balance: z.string().nullable(),
  warnings: z.array(z.string()),
  created_at: z.string(),
  counts: z.record(z.number()),
});

export const importDetailSchema = importSummarySchema.extend({
  bank_account_number: z.string().nullable().optional(),
  transactions: z.array(transactionSchema),
  balance_check: balanceCheckSchema.nullable(),
});

export const postResponseSchema = z.object({
  import_id: z.string(),
  queued: z.number(),
  skipped_duplicates: z.number(),
  job_ids: z.array(z.string()),
  message: z.string(),
});

export const bankInfoSchema = z.object({ key: z.string(), label: z.string(), default_ledger: z.string() });
export const ledgerRuleSchema = z.object({ id: z.string(), keyword: z.string(), ledger_name: z.string() });
export const bankLedgerCreateResultSchema = z.object({
  ledger_name: z.string(),
  status: z.enum(["SUCCEEDED", "FAILED", "UNCERTAIN"]),
  job_id: z.string().nullable(),
  error: z.string().nullable(),
});

export type Transaction = z.infer<typeof transactionSchema>;
export type ImportSummary = z.infer<typeof importSummarySchema>;
export type ImportDetail = z.infer<typeof importDetailSchema>;
export type BankInfo = z.infer<typeof bankInfoSchema>;
export type LedgerRule = z.infer<typeof ledgerRuleSchema>;
export type BankLedgerCreateResult = z.infer<typeof bankLedgerCreateResultSchema>;
