import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { z } from "zod";

import { apiRequest } from "@/lib/api/client";
import { isApiError } from "@/lib/api/errors";
import { queryKeys } from "@/lib/api/query-keys";
import { NO_MUTATION_RETRY } from "@/lib/api/retry";

import { isBusy } from "./logic";
import {
  bankInfoSchema,
  bankLedgerCreateResultSchema,
  importDetailSchema,
  importSummarySchema,
  ledgerRuleSchema,
  postResponseSchema,
  type ImportDetail,
} from "./schemas";

const base = (companyId: string) => `/companies/${companyId}/bank-imports`;

/** GET /bank-imports/banks. 503 means the extraction engine is not installed on the server. */
export function useSupportedBanks() {
  return useQuery({
    queryKey: queryKeys.bankStatementBanks,
    staleTime: 10 * 60_000,
    retry: false,
    queryFn: ({ signal }) => apiRequest("/bank-imports/banks", z.array(bankInfoSchema), { signal }),
  });
}

export function useBankImports(companyId: string | null) {
  return useQuery({
    queryKey: queryKeys.bankImports(companyId ?? "none"),
    enabled: Boolean(companyId),
    refetchInterval: 10_000,
    queryFn: ({ signal }) => apiRequest(base(companyId!), z.array(importSummarySchema), { signal }),
  });
}

/** One import with its rows. Polls every 2s while extraction runs or vouchers are on their way to Tally. */
export function useBankImport(companyId: string | null, importId: string | null) {
  return useQuery<ImportDetail>({
    queryKey: queryKeys.bankImport(companyId ?? "none", importId ?? "none"),
    enabled: Boolean(companyId && importId),
    refetchInterval: (query) => (query.state.data && isBusy(query.state.data) ? 2_000 : false),
    queryFn: ({ signal }) => apiRequest(`${base(companyId!)}/${importId}`, importDetailSchema, { signal }),
  });
}

export function useLedgerRules(companyId: string | null) {
  return useQuery({
    queryKey: [...queryKeys.bankImports(companyId ?? "none"), "ledger-rules"],
    enabled: Boolean(companyId),
    queryFn: ({ signal }) => apiRequest(`${base(companyId!)}/ledger-rules`, z.array(ledgerRuleSchema), { signal }),
  });
}

function useImportMutation<V, R>(
  companyId: string,
  run: (v: V) => Promise<R>,
  importId?: string,
  refreshJobs = false,
) {
  const qc = useQueryClient();
  return useMutation({
    retry: NO_MUTATION_RETRY, // never replay a write that may already have reached Tally
    mutationFn: run,
    onSettled: () => {
      void qc.invalidateQueries({ queryKey: queryKeys.bankImports(companyId) });
      if (importId) void qc.invalidateQueries({ queryKey: queryKeys.bankImport(companyId, importId) });
      if (refreshJobs) void qc.invalidateQueries({ queryKey: queryKeys.jobs });
    },
  });
}

export function useUploadStatement(companyId: string) {
  return useImportMutation(companyId, (v: { file: File; bankKey?: string; pdfPassword?: string; templateId?: string }) => {
    const form = new FormData();
    form.append("file", v.file);
    if (v.bankKey) form.append("bank_key", v.bankKey);
    if (v.pdfPassword) form.append("pdf_password", v.pdfPassword); // sent once over HTTPS; the server never stores it
    if (v.templateId) form.append("template_id", v.templateId);
    return apiRequest(base(companyId), importSummarySchema, { method: "POST", body: form });
  });
}

export function useSetBankLedger(companyId: string, importId: string) {
  return useImportMutation(
    companyId,
    (settings: { bankLedgerName?: string; bankAccountNumber?: string }) =>
      apiRequest(`${base(companyId)}/${importId}`, importDetailSchema, {
        method: "PATCH",
        body: {
          ...(settings.bankLedgerName ? { bank_ledger_name: settings.bankLedgerName } : {}),
          ...(settings.bankAccountNumber ? { bank_account_number: settings.bankAccountNumber } : {}),
        },
      }),
    importId,
  );
}

export function useCreateBankLedger(companyId: string, importId: string) {
  return useImportMutation(companyId, () =>
    apiRequest(`${base(companyId)}/${importId}/create-bank-ledger`, bankLedgerCreateResultSchema, { method: "POST" }),
    importId,
    true,
  );
}

export function useSaveLedgerRule(companyId: string, importId: string) {
  return useImportMutation(companyId, (v: { keyword: string; ledgerName: string }) =>
    apiRequest(`${base(companyId)}/${importId}/ledger-rules`, importDetailSchema, {
      method: "POST",
      body: { keyword: v.keyword, ledger_name: v.ledgerName },
    }),
    importId,
  );
}

export function useDeleteLedgerRule(companyId: string) {
  return useImportMutation(companyId, (ruleId: string) =>
    apiRequest(`${base(companyId)}/ledger-rules/${ruleId}`, z.null(), { method: "DELETE" }),
  );
}

export function useUpdateTransaction(companyId: string, importId: string) {
  return useImportMutation(
    companyId,
    (v: { id: string; body: { date?: string; narration?: string; ledger_name?: string; review_status?: string } }) =>
      apiRequest(`${base(companyId)}/${importId}/transactions/${v.id}`, importDetailSchema, { method: "PATCH", body: v.body }),
    importId,
  );
}

export function useBulkReview(companyId: string, importId: string) {
  return useImportMutation(companyId, (v: { ids: string[]; reviewStatus?: string; ledgerName?: string }) =>
    apiRequest(`${base(companyId)}/${importId}/transactions/bulk`, importDetailSchema, {
      method: "POST",
      body: { transaction_ids: v.ids, review_status: v.reviewStatus, ledger_name: v.ledgerName },
    }),
    importId,
  );
}

export function useAutoAssignLedgers(companyId: string, importId: string) {
  return useImportMutation(
    companyId,
    async (assignments: Array<{ transaction_id: string; ledger_name: string }>) => {
      try {
        return await apiRequest(`${base(companyId)}/${importId}/transactions/auto-assign-ledgers`, z.null(), {
          method: "POST",
          body: { assignments },
        });
      } catch (error) {
        if (!isApiError(error) || error.status !== 405) throw error;

        const byLedger = new Map<string, string[]>();
        for (const assignment of assignments) {
          const transactionIds = byLedger.get(assignment.ledger_name) ?? [];
          transactionIds.push(assignment.transaction_id);
          byLedger.set(assignment.ledger_name, transactionIds);
        }

        for (const [ledgerName, transactionIds] of byLedger) {
          await apiRequest(`${base(companyId)}/${importId}/transactions/bulk`, importDetailSchema, {
            method: "POST",
            body: { transaction_ids: transactionIds, ledger_name: ledgerName },
          });
        }
        return null;
      }
    },
    importId,
  );
}

export function usePostImport(companyId: string, importId: string) {
  return useImportMutation(
    companyId,
    (v: { acknowledgeBalanceIssues: boolean }) =>
      apiRequest(`${base(companyId)}/${importId}/post`, postResponseSchema, {
        method: "POST",
        body: { acknowledge_balance_issues: v.acknowledgeBalanceIssues },
      }),
    importId,
      true,
  );
}

export function useDeleteImport(companyId: string) {
  return useImportMutation(companyId, (importId: string) => apiRequest(`${base(companyId)}/${importId}`, z.null(), { method: "DELETE" }));
}
