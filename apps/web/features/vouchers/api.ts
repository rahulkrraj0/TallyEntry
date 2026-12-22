import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { z } from "zod";

import { apiRequest } from "@/lib/api/client";
import { queryKeys } from "@/lib/api/query-keys";
import { NO_MUTATION_RETRY } from "@/lib/api/retry";
import { mutationResultSchema } from "@/lib/api/schemas";

/* ── Voucher detail schema ──────────────────────────────────── */

const entrySchema = z.object({
  ledger: z.string(),
  amount: z.string(),
  side: z.enum(["Dr", "Cr"]),
  has_bill_allocation: z.boolean().default(false),
  bill_allocations: z.array(z.object({
    name: z.string(),
    bill_type: z.string(),
    amount: z.string(),
  })).default([]),
});
const inventoryLineSchema = z.object({
  stock_item: z.string(), godown: z.string(), batch_name: z.string().default(""), accounting_ledger: z.string().default(""), quantity: z.string(), unit: z.string(),
  rate: z.string(), amount: z.string(), direction: z.enum(["in", "out"]),
});
const stockMovementSchema = z.object({
  stock_item: z.string(),
  batch_name: z.string().default(""),
});
const stockMovementsSchema = z.object({
  items: z.array(stockMovementSchema),
});
export const voucherDetailSchema = z.object({
  guid: z.string(),
  remote_id: z.string().default(""),
  voucher_type: z.string(),
  number: z.string(),
  date: z.string().nullable(),
  reference: z.string(),
  party: z.string(),
  narration: z.string(),
  amount: z.string(),
  is_cancelled: z.boolean(),
  is_optional: z.boolean(),
  entries: z.array(entrySchema),
  inventory: z.array(inventoryLineSchema),
});
export type VoucherDetail = z.infer<typeof voucherDetailSchema>;

/* ── Read hooks ─────────────────────────────────────────────── */

/** GET /companies/{id}/vouchers/{guid} */
export function useVoucherDetail(companyId: string | null, guid: string | null) {
  return useQuery({
    queryKey: queryKeys.voucherDetail(companyId ?? "none", guid ?? "none"),
    enabled: Boolean(companyId && guid),
    queryFn: ({ signal }) =>
      apiRequest(`/companies/${companyId}/vouchers/${guid}`, voucherDetailSchema, { signal }),
  });
}

/** Recent stock movements provide batch names already used for each stock item. */
export function useBatchSuggestions(companyId: string, enabled: boolean) {
  return useQuery({
    queryKey: ["companies", companyId, "inventory", "batch-suggestions"],
    enabled,
    staleTime: 60_000,
    queryFn: ({ signal }) =>
      apiRequest(`/companies/${companyId}/inventory/stock-movements?limit=1000`, stockMovementsSchema, { signal }),
  });
}

/* ── Mutation helper ────────────────────────────────────────── */

function useVoucherMutation<V>(companyId: string, run: (v: V) => Promise<z.infer<typeof mutationResultSchema>>) {
  const qc = useQueryClient();
  return useMutation({
    retry: NO_MUTATION_RETRY, // a replayed write could create a duplicate in Tally
    mutationFn: run,
    onSuccess: () => {
      // Invalidate all voucher-related queries and jobs
      void qc.invalidateQueries({ queryKey: ["companies", companyId] });
      void qc.invalidateQueries({ queryKey: queryKeys.jobs });
    },
  });
}

/* ── Write hooks ────────────────────────────────────────────── */

/** POST /companies/{id}/vouchers — create any voucher type. */
export function useCreateVoucher(companyId: string) {
  return useVoucherMutation(companyId, (body: Record<string, unknown>) =>
    apiRequest(`/companies/${companyId}/vouchers`, mutationResultSchema, { method: "POST", body }),
  );
}

/** PATCH /companies/{id}/vouchers/{guid} — update voucher header, accounting lines, and inventory. */
export function useUpdateVoucher(companyId: string) {
  return useVoucherMutation(companyId, (v: { guid: string; body: Record<string, unknown> }) =>
    apiRequest(`/companies/${companyId}/vouchers/${encodeURIComponent(v.guid)}`, mutationResultSchema, {
      method: "PATCH",
      body: v.body,
    }),
  );
}

/** POST /companies/{id}/vouchers/{guid}/cancel — cancel a voucher. The body must include voucher_type. */
export function useCancelVoucher(companyId: string) {
  return useVoucherMutation(companyId, (v: { guid: string; voucher_type: string }) =>
    apiRequest(`/companies/${companyId}/vouchers/${encodeURIComponent(v.guid)}/cancel`, mutationResultSchema, {
      method: "POST",
      body: { voucher_type: v.voucher_type },
    }),
  );
}
