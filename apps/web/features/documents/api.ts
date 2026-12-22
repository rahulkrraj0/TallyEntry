import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { z } from "zod";

import { apiRequest } from "@/lib/api/client";
import { NO_MUTATION_RETRY } from "@/lib/api/retry";

export const documentSchema = z.object({
  id: z.string(),
  kind: z.string(),
  filename: z.string(),
  content_type: z.string(),
  size_bytes: z.number(),
  sha256: z.string(),
  note: z.string().nullable(),
  meta: z.record(z.string(), z.unknown()),
  ocr_ready: z.boolean().default(false),
  ocr_required: z.boolean().optional(),
  created_at: z.string(),
  created_by: z.string(),
});

const documentPageSchema = z.object({
  items: z.array(documentSchema),
  total: z.number(),
  limit: z.number(),
  offset: z.number(),
  counts_by_kind: z.record(z.string(), z.number()),
});

const decimalSchema = z.union([z.string(), z.number()]);

const importVoucherSchema = z.object({
  index: z.number(),
  voucher_type: z.string(),
  date: z.string().nullable(),
  reference: z.string(),
  narration: z.string(),
  party: z.string().default(""),
  supplier_reference: z.string().nullable().default(null),
  gstin: z.string().default(""),
  place_of_supply: z.string().default(""),
  original_reference: z.string().default(""),
  original_date: z.string().nullable().default(null),
  source_company_name: z.string().default(""),
  source_company_gstin: z.string().default(""),
  seller_name: z.string().default(""),
  seller_gstin: z.string().default(""),
  buyer_name: z.string().default(""),
  buyer_gstin: z.string().default(""),
  requires_party_ledger: z.boolean().default(false),
  invoice_total: decimalSchema.nullable().optional(),
  total: decimalSchema,
  lines: z.array(z.object({
    ledger: z.string(),
    amount: decimalSchema,
    side: z.enum(["Dr", "Cr"]),
    is_party: z.boolean(),
  })),
  inventory: z.array(z.object({
    stock_item: z.string(),
    quantity: decimalSchema,
    unit: z.string(),
    rate: decimalSchema,
    amount: decimalSchema,
    direction: z.enum(["in", "out"]),
    hsn_code: z.string(),
    product_code: z.string().default(""),
    gst_rate: decimalSchema.nullable(),
    additional_description: z.string(),
  })).default([]),
  errors: z.array(z.string()),
  posting: z.object({
    status: z.string(),
    job_id: z.string().nullable().optional(),
    error: z.string().nullable().optional(),
  }).nullable(),
});

export const importPreviewSchema = z.object({
  document_id: z.string(),
  kind: z.string(),
  vouchers: z.array(importVoucherSchema),
  valid_count: z.number(),
  error_count: z.number(),
  posted_count: z.number(),
  warnings: z.array(z.string()),
  checked_against_tally: z.boolean(),
  source_companies: z.array(z.object({ name: z.string(), gstin: z.string() })).default([]),
});

const importPostResultSchema = z.object({
  document_id: z.string(),
  attempted: z.number(),
  succeeded: z.number(),
  failed: z.number(),
  uncertain: z.number(),
  skipped: z.number(),
  remaining: z.number(),
  results: z.array(importVoucherSchema),
});

const exportRequestSchema = z.object({
  report: z.enum([
    "daybook", "sales-register", "purchase-register", "trial-balance", "profit-loss", "balance-sheet",
    "ledger", "receivables", "payables", "stock-summary", "stock-valuation",
  ]),
  from_date: z.string().optional(),
  to_date: z.string().optional(),
  as_on: z.string().optional(),
  ledger: z.string().optional(),
  hide_zero: z.boolean(),
});

export type DocumentRecord = z.infer<typeof documentSchema>;
export type ImportPreview = z.infer<typeof importPreviewSchema>;
export type ImportVoucher = z.infer<typeof importVoucherSchema>;
export type ImportVoucherEdit = Pick<
  ImportVoucher,
  | "index" | "voucher_type" | "date" | "reference" | "narration" | "party" | "supplier_reference"
  | "gstin" | "place_of_supply" | "invoice_total" | "seller_name" | "buyer_name" | "lines" | "inventory"
>;
export type ExportRequest = z.infer<typeof exportRequestSchema>;

const documentsKey = (companyId: string, kind: string, search: string, offset: number) =>
  ["companies", companyId, "documents", kind, search, offset] as const;

export function useDocuments(companyId: string | null, kind: string, search: string, offset: number, extension?: string) {
  const params = new URLSearchParams({ limit: "50", offset: String(offset) });
  if (kind) params.set("kind", kind);
  if (extension) params.set("extension", extension);
  if (search.trim()) params.set("search", search.trim());

  return useQuery({
    queryKey: [...documentsKey(companyId ?? "none", kind, search, offset), extension ?? ""],
    enabled: Boolean(companyId),
    queryFn: ({ signal }) =>
      apiRequest(`/companies/${companyId}/documents?${params}`, documentPageSchema, { signal }),
  });
}

function useDocumentMutation<T, R>(companyId: string, run: (value: T) => Promise<R>) {
  const queryClient = useQueryClient();
  return useMutation({
    retry: NO_MUTATION_RETRY,
    mutationFn: run,
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["companies", companyId, "documents"] });
    },
  });
}

export function useUploadDocument(companyId: string) {
  return useDocumentMutation(companyId, ({ file, kind }: { file: File; kind?: string }) => {
    const form = new FormData();
    form.append("file", file);
    if (kind) form.append("kind", kind);
    return apiRequest(`/companies/${companyId}/documents`, documentSchema, { method: "POST", body: form });
  });
}

export function useDeleteDocument(companyId: string) {
  return useDocumentMutation(companyId, (documentId: string) =>
    apiRequest(`/companies/${companyId}/documents/${documentId}`, z.null(), { method: "DELETE" }),
  );
}

export function useUpdateDocument(companyId: string) {
  return useDocumentMutation(companyId, ({ id, body }: { id: string; body: Record<string, unknown> }) =>
    apiRequest(`/companies/${companyId}/documents/${id}`, documentSchema, { method: "PATCH", body }),
  );
}

export function useImportPreview(
  companyId: string,
  documentId: string | null,
  checkTally: boolean,
  options: {
    targetCompanyId?: string;
    sourceCompanyGstin?: string;
    salesPartyLedger?: string;
    voucherType?: string;
    templateId?: string;
    vouchers?: ImportVoucherEdit[];
    ledgerMappings?: Record<string, string>;
    voucherTypeMappings?: Record<string, string>;
    stockItemMappings?: Record<string, string>;
    unitMappings?: Record<string, string>;
    enabled?: boolean;
  } = {},
) {
  return useQuery({
    queryKey: ["companies", companyId, "documents", documentId, "preview", checkTally, options],
    enabled: Boolean(documentId) && options.enabled !== false,
    queryFn: ({ signal }) =>
      apiRequest(
        `/companies/${companyId}/documents/${documentId}/import/preview`,
        importPreviewSchema,
        {
          method: "POST",
          body: {
            check_tally: checkTally,
            target_company_id: options.targetCompanyId,
            source_company_gstin: options.sourceCompanyGstin,
            sales_party_ledger: options.salesPartyLedger,
            voucher_type: options.voucherType,
            template_id: options.templateId,
            vouchers: options.vouchers,
            ledger_mappings: options.ledgerMappings,
            voucher_type_mappings: options.voucherTypeMappings,
            stock_item_mappings: options.stockItemMappings,
            unit_mappings: options.unitMappings,
          },
          signal,
        },
      ),
  });
}

export function useSaveOcrPages(companyId: string, documentId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    retry: NO_MUTATION_RETRY,
    mutationFn: (pages: string[]) =>
      apiRequest(`/companies/${companyId}/documents/${documentId}/import/ocr`, documentSchema, {
        method: "PUT",
        body: { pages },
      }),
    onSuccess: (document) => {
      void queryClient.invalidateQueries({
        queryKey: ["companies", companyId, "documents", documentId, "preview"],
      });
      void queryClient.invalidateQueries({ queryKey: ["companies", companyId, "documents"] });
      return document;
    },
  });
}

export function usePostDocumentImport(companyId: string, documentId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    retry: NO_MUTATION_RETRY,
    mutationFn: (body: {
      target_company_id?: string;
      source_company_gstin?: string;
      sales_party_ledger?: string;
      voucher_type?: string;
      template_id?: string;
      vouchers?: ImportVoucherEdit[];
      ledger_mappings?: Record<string, string>;
      voucher_type_mappings?: Record<string, string>;
      stock_item_mappings?: Record<string, string>;
      unit_mappings?: Record<string, string>;
    }) =>
      apiRequest(`/companies/${companyId}/documents/${documentId}/import/post`, importPostResultSchema, {
        method: "POST",
        body: { auto_number: false, limit: 100, ...body },
      }),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["companies", companyId, "documents"] });
      void queryClient.invalidateQueries({ queryKey: ["jobs"] });
    },
    onSettled: () => {
      void queryClient.invalidateQueries({
        queryKey: ["companies", companyId, "documents", documentId, "preview"],
      });
    },
  });
}

export function useCreateExport(companyId: string) {
  return useDocumentMutation(companyId, (request: ExportRequest) =>
    apiRequest(`/companies/${companyId}/exports`, documentSchema, { method: "POST", body: request }),
  );
}
