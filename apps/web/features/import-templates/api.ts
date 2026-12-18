import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { z } from "zod";

import { apiRequest } from "@/lib/api/client";
import { NO_MUTATION_RETRY } from "@/lib/api/retry";

export const importTemplateSchema = z.object({
  id: z.string(),
  name: z.string(),
  kind: z.enum(["bank_statement", "invoice"]),
  file_format: z.enum(["spreadsheet", "pdf"]),
  mapping: z.record(z.string(), z.string()),
  created_at: z.string(),
});

export const inspectTemplateSchema = z.object({
  file_format: z.enum(["spreadsheet", "pdf"]),
  columns: z.array(z.string()),
  sample_rows: z.array(z.array(z.string())),
  text_lines: z.array(z.string()),
});

export type ImportTemplate = z.infer<typeof importTemplateSchema>;
export type TemplateKind = ImportTemplate["kind"];
export type InspectedTemplate = z.infer<typeof inspectTemplateSchema>;

const base = (companyId: string) => `/companies/${companyId}/import-templates`;

export function useImportTemplates(companyId: string, kind: TemplateKind) {
  return useQuery({
    queryKey: [...["companies", companyId, "import-templates"], kind],
    queryFn: ({ signal }) =>
      apiRequest(`${base(companyId)}?kind=${kind}`, z.array(importTemplateSchema), { signal }),
  });
}

export function useInspectImportTemplate(companyId: string) {
  return useMutation({
    retry: NO_MUTATION_RETRY,
    mutationFn: ({ file, kind }: { file: File; kind: TemplateKind }) => {
      const form = new FormData();
      form.append("file", file);
      form.append("kind", kind);
      return apiRequest(`${base(companyId)}/inspect`, inspectTemplateSchema, { method: "POST", body: form });
    },
  });
}

export function useInspectDocumentForTemplate(companyId: string) {
  return useMutation({
    retry: NO_MUTATION_RETRY,
    mutationFn: (documentId: string) =>
      apiRequest(`${base(companyId)}/inspect-document/${documentId}`, inspectTemplateSchema, { method: "POST" }),
  });
}

export function useSaveImportTemplate(companyId: string, kind: TemplateKind) {
  const queryClient = useQueryClient();
  return useMutation({
    retry: NO_MUTATION_RETRY,
    mutationFn: (body: { name: string; kind: TemplateKind; file_format: "spreadsheet" | "pdf"; mapping: Record<string, string> }) =>
      apiRequest(base(companyId), importTemplateSchema, { method: "POST", body }),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: [...["companies", companyId, "import-templates"], kind] });
    },
  });
}

export function useUpdateImportTemplate(companyId: string, kind: TemplateKind) {
  const queryClient = useQueryClient();
  return useMutation({
    retry: NO_MUTATION_RETRY,
    mutationFn: ({ id, name, mapping }: { id: string; name: string; mapping: Record<string, string> }) =>
      apiRequest(`${base(companyId)}/${id}`, importTemplateSchema, { method: "PATCH", body: { name, mapping } }),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: [...["companies", companyId, "import-templates"], kind] });
    },
  });
}

export function useDeleteImportTemplate(companyId: string, kind: TemplateKind) {
  const queryClient = useQueryClient();
  return useMutation({
    retry: NO_MUTATION_RETRY,
    mutationFn: (id: string) => apiRequest(`${base(companyId)}/${id}`, z.null(), { method: "DELETE" }),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: [...["companies", companyId, "import-templates"], kind] });
    },
  });
}
