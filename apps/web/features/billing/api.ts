import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { z } from "zod";

import { apiDownload, apiRequest } from "@/lib/api/client";
import { queryKeys } from "@/lib/api/query-keys";
import { NO_MUTATION_RETRY } from "@/lib/api/retry";
import {
  adminAuditPageSchema,
  adminOverviewSchema,
  billingSchema,
  importTemplateReviewSchema,
  messageSchema,
  unsupportedFileSchema,
} from "@/lib/api/schemas";

const keys = {
  billing: ["billing"] as const,
  admin: ["platform-admin", "overview"] as const,
  importTemplateReviews: ["platform-admin", "import-template-reviews"] as const,
};

const databaseRestoreSchema = z.object({
  database_name: z.string(),
  message: z.string(),
});

export function useBilling() {
  return useQuery({
    queryKey: keys.billing,
    queryFn: ({ signal }) => apiRequest("/billing", billingSchema, { signal }),
  });
}

export function useSubmitPayment() {
  const qc = useQueryClient();
  return useMutation({
    retry: NO_MUTATION_RETRY,
    mutationFn: (payment_reference: string) =>
      apiRequest("/billing/payments", billingSchema.shape.payments.element, {
        method: "POST",
        body: { payment_reference },
      }),
    onSuccess: () => void qc.invalidateQueries({ queryKey: keys.billing }),
  });
}

export function useUpdatePayoutDetails() {
  const qc = useQueryClient();
  return useMutation({
    retry: NO_MUTATION_RETRY,
    mutationFn: (body: { payout_upi_id: string; payout_contact_phone: string }) =>
      apiRequest("/billing/payout-details", z.object({
        payout_upi_id: z.string(),
        payout_contact_phone: z.string(),
      }), { method: "PATCH", body }),
    onSuccess: () => void qc.invalidateQueries({ queryKey: keys.billing }),
  });
}

export function useAdminOverview(enabled: boolean) {
  return useQuery({
    queryKey: keys.admin,
    enabled,
    queryFn: ({ signal }) => apiRequest("/billing/admin/overview", adminOverviewSchema, { signal }),
  });
}

export function useAdminAudit(enabled: boolean, page: number) {
  const offset = page * 25;
  return useQuery({
    queryKey: [...keys.admin, "audit", page],
    enabled,
    queryFn: ({ signal }) =>
      apiRequest(`/billing/admin/audit?limit=25&offset=${offset}`, adminAuditPageSchema, { signal }),
  });
}

export function useAdminImportTemplateReviews(enabled: boolean) {
  return useQuery({
    queryKey: keys.importTemplateReviews,
    enabled,
    queryFn: ({ signal }) =>
      apiRequest("/admin/import-templates/reviews", z.array(importTemplateReviewSchema), { signal }),
  });
}

export function useAdminDatabaseBackup() {
  return useMutation({
    retry: NO_MUTATION_RETRY,
    mutationFn: async () => {
      const blob = await apiDownload("/billing/admin/database/backup");
      const url = URL.createObjectURL(blob);
      const anchor = document.createElement("a");
      anchor.href = url;
      anchor.download = `tallyentry-backup-${new Date().toISOString().replace(/[:.]/g, "-")}.dump`;
      anchor.click();
      window.setTimeout(() => URL.revokeObjectURL(url), 60_000);
    },
  });
}

export function useAdminDatabaseRestore() {
  return useMutation({
    retry: NO_MUTATION_RETRY,
    mutationFn: ({ file, databaseName }: { file: File; databaseName: string }) => {
      const form = new FormData();
      form.append("file", file);
      form.append("database_name", databaseName);
      return apiRequest("/billing/admin/database/restore", databaseRestoreSchema, {
        method: "POST",
        body: form,
      });
    },
  });
}

export function useReviewImportTemplate() {
  const qc = useQueryClient();
  return useMutation({
    retry: NO_MUTATION_RETRY,
    mutationFn: (input: { id: string; status: "approved" | "rejected"; note: string }) =>
      apiRequest(`/admin/import-templates/reviews/${input.id}`, importTemplateReviewSchema, {
        method: "PATCH",
        body: { status: input.status, note: input.note || undefined },
      }),
    onSuccess: () => void qc.invalidateQueries({ queryKey: keys.importTemplateReviews }),
  });
}

export function useReviewPayment() {
  const qc = useQueryClient();
  return useMutation({
    retry: NO_MUTATION_RETRY,
    mutationFn: (input: { id: string; decision: "approve" | "reject"; note: string }) =>
      apiRequest(`/billing/admin/payments/${input.id}/${input.decision}`, messageSchema.extend({
        expires_at: z.string().optional(),
        referral_reward_paise: z.number().optional(),
      }), {
        method: "POST",
        body: input.decision === "approve" ? { note: input.note || undefined } : { reason: input.note },
      }),
    onSuccess: () => void qc.invalidateQueries({ queryKey: keys.admin }),
  });
}

export function useMarkRewardPaid() {
  const qc = useQueryClient();
  return useMutation({
    retry: NO_MUTATION_RETRY,
    mutationFn: (id: string) =>
      apiRequest(`/billing/admin/rewards/${id}/mark-paid`, messageSchema, { method: "POST", body: {} }),
    onSuccess: () => void qc.invalidateQueries({ queryKey: keys.admin }),
  });
}

export function useGrantSubscription() {
  const qc = useQueryClient();
  return useMutation({
    retry: NO_MUTATION_RETRY,
    mutationFn: (input: { organizationId: string; reason: string }) =>
      apiRequest(`/billing/admin/organizations/${input.organizationId}/grant-28-days`, messageSchema.extend({
        expires_at: z.string(),
      }), { method: "POST", body: { reason: input.reason } }),
    onSuccess: () => void qc.invalidateQueries({ queryKey: keys.admin }),
  });
}

export function useSetUserActive() {
  const qc = useQueryClient();
  return useMutation({
    retry: NO_MUTATION_RETRY,
    mutationFn: (input: { userId: string; is_active: boolean; reason: string }) =>
      apiRequest(`/billing/admin/users/${input.userId}/active`, messageSchema.extend({
        is_active: z.boolean(),
      }), { method: "PATCH", body: { is_active: input.is_active, reason: input.reason } }),
    onSuccess: () => void qc.invalidateQueries({ queryKey: keys.admin }),
  });
}

export function useAdminUnsupportedFiles(enabled: boolean, status: "open" | "resolved" | "all") {
  return useQuery({
    queryKey: queryKeys.adminUnsupportedFiles(status),
    enabled,
    queryFn: ({ signal }) =>
      apiRequest(`/admin/unsupported-files?status=${status}`, z.array(unsupportedFileSchema), { signal }),
  });
}

export function useDownloadUnsupportedFile() {
  return useMutation({
    retry: NO_MUTATION_RETRY,
    mutationFn: async (input: { id: string; filename: string }) => {
      const blob = await apiDownload(`/admin/unsupported-files/${input.id}/download`);
      const url = URL.createObjectURL(blob);
      const anchor = document.createElement("a");
      anchor.href = url;
      anchor.download = input.filename;
      anchor.click();
      window.setTimeout(() => URL.revokeObjectURL(url), 60_000);
    },
  });
}

export function useUpdateUnsupportedFileStatus() {
  const qc = useQueryClient();
  return useMutation({
    retry: NO_MUTATION_RETRY,
    mutationFn: (input: { id: string; status: "open" | "resolved" }) =>
      apiRequest(`/admin/unsupported-files/${input.id}`, unsupportedFileSchema, {
        method: "PATCH",
        body: { status: input.status },
      }),
    onSuccess: () => void qc.invalidateQueries({ queryKey: ["platform-admin", "unsupported-files"] }),
  });
}

export function useDeleteUnsupportedFile() {
  const qc = useQueryClient();
  return useMutation({
    retry: NO_MUTATION_RETRY,
    mutationFn: (id: string) =>
      apiRequest(`/admin/unsupported-files/${id}`, z.null(), { method: "DELETE" }),
    onSuccess: () => void qc.invalidateQueries({ queryKey: ["platform-admin", "unsupported-files"] }),
  });
}
