import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { z } from "zod";

import { apiRequest } from "@/lib/api/client";
import { NO_MUTATION_RETRY } from "@/lib/api/retry";

export const aiKeySchema = z.object({
  id: z.string(),
  owner_type: z.string(),
  label: z.string(),
  provider: z.string(),
  base_url: z.string(),
  key_hint: z.string(),
  text_model: z.string(),
  vision_model: z.string(),
  priority: z.number(),
  is_enabled: z.boolean(),
  status: z.string(),
  cooldown_until: z.string().nullable().optional(),
  last_error_code: z.string().nullable().optional(),
  last_error_message: z.string().nullable().optional(),
  last_used_at: z.string().nullable().optional(),
  created_at: z.string(),
});

export const aiKeyTestSchema = z.object({
  ok: z.boolean(),
  status: z.string(),
  message: z.string(),
  latency_ms: z.number(),
  key: aiKeySchema,
});

export const aiWalletSchema = z.object({
  organization_id: z.string(),
  balance_credits: z.number(),
  balance_inr: z.number(),
  credits_per_inr: z.number(),
  free_grant_claimed: z.boolean(),
  free_starter_credits: z.number(),
  allow_platform_fallback_after_byok: z.boolean(),
  lifetime_recharged_credits: z.number(),
  lifetime_used_credits: z.number(),
  low_balance_threshold: z.number(),
  is_low_balance: z.boolean(),
  upi_id: z.string(),
  byok_requires_active_subscription: z.boolean(),
  has_active_subscription: z.boolean(),
  max_user_keys: z.number(),
  platform_available: z.boolean(),
  default_text_model: z.string(),
  default_vision_model: z.string(),
});

export const aiTransactionSchema = z.object({
  id: z.string(),
  tx_type: z.string(),
  credits_delta: z.number(),
  balance_after: z.number(),
  reference_id: z.string().nullable().optional(),
  note: z.string(),
  created_at: z.string(),
});

export const aiPackSchema = z.object({
  id: z.string(),
  name: z.string(),
  amount_paise: z.number(),
  credits: z.number(),
  bonus_credits: z.number(),
  description: z.string(),
  is_active: z.boolean(),
  sort_order: z.number(),
});

export const aiRechargeSchema = z.object({
  id: z.string(),
  organization_id: z.string(),
  organization_name: z.string().nullable().optional(),
  requested_by_user_id: z.string(),
  pack_id: z.string().nullable().optional(),
  pack_name: z.string(),
  amount_paise: z.number(),
  credits_to_add: z.number(),
  payment_reference: z.string(),
  status: z.string(),
  submitted_at: z.string(),
  decided_at: z.string().nullable().optional(),
  decision_note: z.string().nullable().optional(),
});

export const aiSettingsSchema = z.object({
  free_starter_credits: z.number(),
  usd_to_inr_rate: z.number(),
  markup_multiplier: z.number(),
  credits_per_inr: z.number(),
  default_text_model: z.string(),
  default_vision_model: z.string(),
  default_fallback_model: z.string(),
  data_collection_policy: z.string(),
  max_user_keys: z.number(),
  max_vision_pages: z.number(),
  byok_requires_active_subscription: z.boolean(),
  upi_id: z.string(),
  updated_at: z.string(),
});

export const aiUsageSummarySchema = z.object({
  model: z.string(),
  key_owner_type: z.string(),
  prompt_tokens: z.number(),
  completion_tokens: z.number(),
  credits_charged: z.number(),
  cached: z.boolean(),
  latency_ms: z.number(),
});

export const suggestTemplateOutSchema = z.object({
  suggested_name: z.string(),
  mapping: z.record(z.string(), z.string()),
  warnings: z.array(z.string()),
  dry_run_valid: z.boolean(),
  dry_run_errors: z.array(z.string()),
  auto_saved: z.boolean().optional().default(false),
  saved_template_id: z.string().nullable().optional(),
  saved_template_name: z.string().nullable().optional(),
  usage: aiUsageSummarySchema,
});

export const aiOcrOutSchema = z.object({
  document_id: z.string(),
  pages: z.array(z.string()),
  is_handwritten: z.boolean(),
  usage: aiUsageSummarySchema,
});

export const aiDraftExtractOutSchema = z.object({
  document_id: z.string(),
  vouchers: z.array(
    z.object({
      index: z.number(),
      voucher_type: z.string(),
      date: z.string().nullable().optional(),
      reference: z.string(),
      narration: z.string(),
      party: z.string(),
      gstin: z.string(),
      invoice_total: z.string().nullable().optional(),
      lines: z.array(
        z.object({
          ledger: z.string(),
          amount: z.string(),
          side: z.enum(["Dr", "Cr"]),
          is_party: z.boolean(),
        }),
      ),
      errors: z.array(z.string()),
    }),
  ),
  warnings: z.array(z.string()),
  usage: aiUsageSummarySchema,
});

export const aiAdminAnalyticsSchema = z.object({
  recharge_revenue_inr: z.number(),
  openrouter_spend_inr: z.number(),
  openrouter_spend_usd: z.number(),
  free_starter_credits_granted: z.number(),
  free_starter_estimated_inr: z.number(),
  net_profit_inr: z.number(),
  total_calls: z.number(),
  cached_calls: z.number(),
  byok_calls: z.number(),
  platform_calls: z.number(),
  failed_calls: z.number(),
  total_prompt_tokens: z.number(),
  total_completion_tokens: z.number(),
  pending_recharges: z.number(),
  active_platform_keys: z.number(),
  exhausted_platform_keys: z.number(),
  recent_usage: z.array(
    z.object({
      id: z.string(),
      task: z.string(),
      key_owner_type: z.string(),
      model: z.string(),
      prompt_tokens: z.number(),
      completion_tokens: z.number(),
      provider_cost_usd: z.number(),
      credits_charged: z.number(),
      cached: z.boolean(),
      status: z.string(),
      latency_ms: z.number(),
      created_at: z.string(),
    }),
  ),
});

export type AIKey = z.infer<typeof aiKeySchema>;
export type AIWallet = z.infer<typeof aiWalletSchema>;
export type AIRechargePack = z.infer<typeof aiPackSchema>;
export type AIRecharge = z.infer<typeof aiRechargeSchema>;
export type AISettings = z.infer<typeof aiSettingsSchema>;
export type SuggestTemplateOut = z.infer<typeof suggestTemplateOutSchema>;

export function useAiWallet(enabled = true) {
  return useQuery({
    queryKey: ["ai", "wallet"],
    enabled,
    queryFn: ({ signal }) => apiRequest("/ai/wallet", aiWalletSchema, { signal }),
  });
}

export function useUpdateAiWallet() {
  const qc = useQueryClient();
  return useMutation({
    retry: NO_MUTATION_RETRY,
    mutationFn: (body: { allow_platform_fallback_after_byok?: boolean; low_balance_threshold?: number }) =>
      apiRequest("/ai/wallet", aiWalletSchema, { method: "PATCH", body }),
    onSuccess: () => void qc.invalidateQueries({ queryKey: ["ai", "wallet"] }),
  });
}

export function useClaimStarterCredits() {
  const qc = useQueryClient();
  return useMutation({
    retry: NO_MUTATION_RETRY,
    mutationFn: () =>
      apiRequest("/ai/wallet/claim-starter", z.object({ granted_credits: z.number(), message: z.string(), wallet: aiWalletSchema }), {
        method: "POST",
      }),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ["ai", "wallet"] });
      void qc.invalidateQueries({ queryKey: ["ai", "transactions"] });
    },
  });
}

export function useAiTransactions(enabled = true) {
  return useQuery({
    queryKey: ["ai", "transactions"],
    enabled,
    queryFn: ({ signal }) => apiRequest("/ai/wallet/transactions", z.array(aiTransactionSchema), { signal }),
  });
}

export function useAiRechargePacks(enabled = true) {
  return useQuery({
    queryKey: ["ai", "packs"],
    enabled,
    queryFn: ({ signal }) => apiRequest("/ai/recharge-packs", z.array(aiPackSchema), { signal }),
  });
}

export function useMyAiRecharges(enabled = true) {
  return useQuery({
    queryKey: ["ai", "recharges"],
    enabled,
    queryFn: ({ signal }) => apiRequest("/ai/recharges", z.array(aiRechargeSchema), { signal }),
  });
}

export function useSubmitAiRecharge() {
  const qc = useQueryClient();
  return useMutation({
    retry: NO_MUTATION_RETRY,
    mutationFn: (body: { pack_id: string; payment_reference: string }) =>
      apiRequest("/ai/recharges", aiRechargeSchema, { method: "POST", body }),
    onSuccess: () => void qc.invalidateQueries({ queryKey: ["ai", "recharges"] }),
  });
}

export function useOrgAiKeys(enabled = true) {
  return useQuery({
    queryKey: ["ai", "keys"],
    enabled,
    queryFn: ({ signal }) => apiRequest("/ai/keys", z.array(aiKeySchema), { signal }),
  });
}

export function useCreateOrgAiKey() {
  const qc = useQueryClient();
  return useMutation({
    retry: NO_MUTATION_RETRY,
    mutationFn: (body: {
      label: string;
      provider: "openrouter" | "openai_compatible";
      base_url: string;
      api_key: string;
      text_model?: string;
      vision_model?: string;
    }) => apiRequest("/ai/keys", aiKeySchema, { method: "POST", body }),
    onSuccess: () => void qc.invalidateQueries({ queryKey: ["ai", "keys"] }),
  });
}

export function useUpdateOrgAiKey() {
  const qc = useQueryClient();
  return useMutation({
    retry: NO_MUTATION_RETRY,
    mutationFn: ({ id, ...body }: { id: string; is_enabled?: boolean; label?: string; text_model?: string; vision_model?: string; api_key?: string }) =>
      apiRequest(`/ai/keys/${id}`, aiKeySchema, { method: "PATCH", body }),
    onSuccess: () => void qc.invalidateQueries({ queryKey: ["ai", "keys"] }),
  });
}

export function useDeleteOrgAiKey() {
  const qc = useQueryClient();
  return useMutation({
    retry: NO_MUTATION_RETRY,
    mutationFn: (id: string) => apiRequest(`/ai/keys/${id}`, z.null(), { method: "DELETE" }),
    onSuccess: () => void qc.invalidateQueries({ queryKey: ["ai", "keys"] }),
  });
}

export function useReorderOrgAiKeys() {
  const qc = useQueryClient();
  return useMutation({
    retry: NO_MUTATION_RETRY,
    mutationFn: (key_ids: string[]) => apiRequest("/ai/keys/reorder", z.array(aiKeySchema), { method: "PATCH", body: { key_ids } }),
    onSuccess: () => void qc.invalidateQueries({ queryKey: ["ai", "keys"] }),
  });
}

export function useTestOrgAiKey() {
  const qc = useQueryClient();
  return useMutation({
    retry: NO_MUTATION_RETRY,
    mutationFn: (id: string) => apiRequest(`/ai/keys/${id}/test`, aiKeyTestSchema, { method: "POST" }),
    onSuccess: () => void qc.invalidateQueries({ queryKey: ["ai", "keys"] }),
  });
}

export function useResetOrgAiKey() {
  const qc = useQueryClient();
  return useMutation({
    retry: NO_MUTATION_RETRY,
    mutationFn: (id: string) => apiRequest(`/ai/keys/${id}/reset`, aiKeySchema, { method: "POST" }),
    onSuccess: () => void qc.invalidateQueries({ queryKey: ["ai", "keys"] }),
  });
}

// ---------- company AI actions

export function useAiSuggestTemplate(companyId: string) {
  const qc = useQueryClient();
  return useMutation({
    retry: NO_MUTATION_RETRY,
    mutationFn: (body: {
      kind: "bank_statement" | "invoice";
      file_format: "spreadsheet" | "pdf";
      columns: string[];
      sample_rows: string[][];
      text_lines: string[];
      document_id?: string;
    }) => apiRequest(`/companies/${companyId}/ai/suggest-template`, suggestTemplateOutSchema, { method: "POST", body }),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ["ai", "wallet"] });
      void qc.invalidateQueries({ queryKey: ["ai", "transactions"] });
      void qc.invalidateQueries({ queryKey: ["companies", companyId, "import-templates"] });
    },
  });
}

export function useAiOcrDocument(companyId: string, documentId: string) {
  const qc = useQueryClient();
  return useMutation({
    retry: NO_MUTATION_RETRY,
    mutationFn: (body: { images?: string[]; max_pages?: number; page_offset?: number; append?: boolean }) =>
      apiRequest(`/companies/${companyId}/documents/${documentId}/ai/ocr`, aiOcrOutSchema, { method: "POST", body }),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ["ai", "wallet"] });
      void qc.invalidateQueries({ queryKey: ["ai", "transactions"] });
      void qc.invalidateQueries({ queryKey: ["companies", companyId, "import-templates"] });
    },
  });
}

export function useAiExtractDrafts(companyId: string, documentId: string) {
  const qc = useQueryClient();
  return useMutation({
    retry: NO_MUTATION_RETRY,
    mutationFn: (body: { voucher_type?: string; text_override?: string }) =>
      apiRequest(`/companies/${companyId}/documents/${documentId}/ai/extract-drafts`, aiDraftExtractOutSchema, {
        method: "POST",
        body,
      }),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ["ai", "wallet"] });
      void qc.invalidateQueries({ queryKey: ["ai", "transactions"] });
      void qc.invalidateQueries({ queryKey: ["companies", companyId, "import-templates"] });
    },
  });
}

// ---------- platform admin

export function useAdminAiSettings(enabled = true) {
  return useQuery({
    queryKey: ["admin", "ai", "settings"],
    enabled,
    queryFn: ({ signal }) => apiRequest("/admin/ai/settings", aiSettingsSchema, { signal }),
  });
}

export function useUpdateAdminAiSettings() {
  const qc = useQueryClient();
  return useMutation({
    retry: NO_MUTATION_RETRY,
    mutationFn: (body: Partial<Omit<AISettings, "updated_at">>) =>
      apiRequest("/admin/ai/settings", aiSettingsSchema, { method: "PATCH", body }),
    onSuccess: () => void qc.invalidateQueries({ queryKey: ["admin", "ai", "settings"] }),
  });
}

export function useAdminAiAnalytics(enabled = true) {
  return useQuery({
    queryKey: ["admin", "ai", "analytics"],
    enabled,
    queryFn: ({ signal }) => apiRequest("/admin/ai/analytics", aiAdminAnalyticsSchema, { signal }),
  });
}

export function useAdminAiKeys(enabled = true) {
  return useQuery({
    queryKey: ["admin", "ai", "keys"],
    enabled,
    queryFn: ({ signal }) => apiRequest("/admin/ai/keys", z.array(aiKeySchema), { signal }),
  });
}

export function useCreateAdminAiKey() {
  const qc = useQueryClient();
  return useMutation({
    retry: NO_MUTATION_RETRY,
    mutationFn: (body: {
      label: string;
      provider: "openrouter" | "openai_compatible";
      base_url: string;
      api_key: string;
      text_model?: string;
      vision_model?: string;
    }) => apiRequest("/admin/ai/keys", aiKeySchema, { method: "POST", body }),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ["admin", "ai", "keys"] });
      void qc.invalidateQueries({ queryKey: ["admin", "ai", "analytics"] });
    },
  });
}

export function useUpdateAdminAiKey() {
  const qc = useQueryClient();
  return useMutation({
    retry: NO_MUTATION_RETRY,
    mutationFn: ({ id, ...body }: { id: string; is_enabled?: boolean; label?: string; text_model?: string; vision_model?: string; api_key?: string }) =>
      apiRequest(`/admin/ai/keys/${id}`, aiKeySchema, { method: "PATCH", body }),
    onSuccess: () => void qc.invalidateQueries({ queryKey: ["admin", "ai", "keys"] }),
  });
}

export function useDeleteAdminAiKey() {
  const qc = useQueryClient();
  return useMutation({
    retry: NO_MUTATION_RETRY,
    mutationFn: (id: string) => apiRequest(`/admin/ai/keys/${id}`, z.null(), { method: "DELETE" }),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ["admin", "ai", "keys"] });
      void qc.invalidateQueries({ queryKey: ["admin", "ai", "analytics"] });
    },
  });
}

export function useReorderAdminAiKeys() {
  const qc = useQueryClient();
  return useMutation({
    retry: NO_MUTATION_RETRY,
    mutationFn: (key_ids: string[]) => apiRequest("/admin/ai/keys/reorder", z.array(aiKeySchema), { method: "PATCH", body: { key_ids } }),
    onSuccess: () => void qc.invalidateQueries({ queryKey: ["admin", "ai", "keys"] }),
  });
}

export function useTestAdminAiKey() {
  const qc = useQueryClient();
  return useMutation({
    retry: NO_MUTATION_RETRY,
    mutationFn: (id: string) => apiRequest(`/admin/ai/keys/${id}/test`, aiKeyTestSchema, { method: "POST" }),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ["admin", "ai", "keys"] });
      void qc.invalidateQueries({ queryKey: ["admin", "ai", "analytics"] });
    },
  });
}

export function useResetAdminAiKey() {
  const qc = useQueryClient();
  return useMutation({
    retry: NO_MUTATION_RETRY,
    mutationFn: (id: string) => apiRequest(`/admin/ai/keys/${id}/reset`, aiKeySchema, { method: "POST" }),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ["admin", "ai", "keys"] });
      void qc.invalidateQueries({ queryKey: ["admin", "ai", "analytics"] });
    },
  });
}

export function useAdminAiRecharges(enabled = true, statusFilter: "pending" | "approved" | "rejected" | "all" = "pending") {
  return useQuery({
    queryKey: ["admin", "ai", "recharges", statusFilter],
    enabled,
    queryFn: ({ signal }) => apiRequest(`/admin/ai/recharges?status=${statusFilter}`, z.array(aiRechargeSchema), { signal }),
  });
}

export function useDecideAdminAiRecharge() {
  const qc = useQueryClient();
  return useMutation({
    retry: NO_MUTATION_RETRY,
    mutationFn: ({ id, action, note }: { id: string; action: "approve" | "reject"; note?: string }) =>
      apiRequest(`/admin/ai/recharges/${id}`, aiRechargeSchema, { method: "PATCH", body: { action, note } }),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ["admin", "ai", "recharges"] });
      void qc.invalidateQueries({ queryKey: ["admin", "ai", "analytics"] });
    },
  });
}

export function useAdminAdjustAiWallet() {
  const qc = useQueryClient();
  return useMutation({
    retry: NO_MUTATION_RETRY,
    mutationFn: ({ organizationId, credits_delta, reason }: { organizationId: string; credits_delta: number; reason: string }) =>
      apiRequest(`/admin/ai/wallets/${organizationId}/adjust`, aiWalletSchema, {
        method: "POST",
        body: { credits_delta, reason },
      }),
    onSuccess: () => void qc.invalidateQueries({ queryKey: ["admin", "ai", "analytics"] }),
  });
}
