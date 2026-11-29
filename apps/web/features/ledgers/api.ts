import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { z } from "zod";

import { apiRequest } from "@/lib/api/client";
import { ApiError } from "@/lib/api/errors";
import { queryKeys } from "@/lib/api/query-keys";
import { NO_MUTATION_RETRY } from "@/lib/api/retry";
import { mutationResultSchema } from "@/lib/api/schemas";

import { describeShape, normalizeLedgers } from "./normalize";

/** GET /companies/{id}/ledgers. Fetched from Tally on every load; the API keeps no ledger cache yet. */
export function useLedgers(companyId: string | null) {
  return useQuery({
    queryKey: queryKeys.ledgers(companyId ?? "none"),
    enabled: Boolean(companyId),
    staleTime: 15_000,
    queryFn: async ({ signal }) => {
      const payload = await apiRequest(`/companies/${companyId}/ledgers`, z.unknown(), { signal });
      const normalized = normalizeLedgers(payload);
      if (!normalized) {
        throw new ApiError(
          `The connector returned ledgers in a format TallyEntry does not recognise (${describeShape(payload)}).`,
          200,
          "unknown",
        );
      }
      return normalized;
    },
  });
}

export function useLedgerGroups(companyId: string | null) {
  return useQuery({
    queryKey: queryKeys.ledgerGroups(companyId ?? "none"),
    enabled: Boolean(companyId),
    staleTime: 60_000,
    queryFn: ({ signal }) =>
      apiRequest(`/companies/${companyId}/ledger-groups`, z.object({ groups: z.array(z.string()) }), { signal }),
  });
}

function useLedgerMutation<V>(companyId: string, run: (v: V) => Promise<z.infer<typeof mutationResultSchema>>) {
  const qc = useQueryClient();
  return useMutation({
    retry: NO_MUTATION_RETRY, // a replayed write could create a duplicate in Tally
    mutationFn: run,
    // SUCCEEDED and UNCERTAIN both refresh the list: after an uncertain write, Tally is the only source of truth.
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: queryKeys.ledgers(companyId) });
      void qc.invalidateQueries({ queryKey: queryKeys.jobs });
    },
  });
}

export function useCreateLedger(companyId: string) {
  return useLedgerMutation(companyId, (body: Record<string, string>) =>
    apiRequest(`/companies/${companyId}/ledgers`, mutationResultSchema, { method: "POST", body }),
  );
}

export function useUpdateLedger(companyId: string) {
  return useLedgerMutation(companyId, (v: { id: string; body: Record<string, string> }) =>
    apiRequest(`/companies/${companyId}/ledgers/${encodeURIComponent(v.id)}`, mutationResultSchema, { method: "PATCH", body: v.body }),
  );
}

export function useDeleteLedger(companyId: string) {
  return useLedgerMutation(companyId, (id: string) =>
    apiRequest(`/companies/${companyId}/ledgers/${encodeURIComponent(id)}`, mutationResultSchema, { method: "DELETE" }),
  );
}
