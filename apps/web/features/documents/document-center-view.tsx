"use client";

import { Download, FileUp, Eye, Pencil, Trash2 } from "lucide-react";
import Link from "next/link";
import { useEffect, useMemo, useState, type FormEvent } from "react";

import { ConfirmDialog } from "@/components/dialogs/confirm-dialog";
import { EmptyState } from "@/components/feedback/empty-state";
import { ErrorState } from "@/components/feedback/error-state";
import { Dialog } from "@/components/ui/dialog";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import { useActiveCompany } from "@/features/companies/company-selector";
import { useCompanies } from "@/features/companies/api";
import { useBilling } from "@/features/billing/api";
import { hasUploadAccess } from "@/features/billing/plan-access";
import { FormError } from "@/features/auth/form-error";
import { LedgerFormDialog } from "@/features/ledgers/ledger-form-dialog";
import { useLedgerGroups, useLedgers } from "@/features/ledgers/api";
import { CatalogMasterDialog } from "@/features/accounting/catalog-master-dialog";
import { useQueryClient } from "@tanstack/react-query";
import { describeError } from "@/lib/api/errors";
import type { MutationResult } from "@/lib/api/schemas";
import { TemplateDownloadMenu } from "./template-download-menu";
import { ImportTemplateEditor } from "@/features/import-templates/import-template-editor";
import { useImportTemplates } from "@/features/import-templates/api";

import {
  useCreateExport,
  useDeleteDocument,
  useDocuments,
  useImportPreview,
  usePostDocumentImport,
  useUploadDocument,
  useUpdateDocument,
  type DocumentRecord,
  type ExportRequest,
  type ImportPreview,
} from "./api";

const API_URL = (process.env.NEXT_PUBLIC_API_URL ?? "").replace(/\/+$/, "");
const DOCUMENTS_PAGE_SIZE = 50;

type MissingMaster =
  | { kind: "ledger"; name: string; parentGroup: string }
  | { kind: "stock-item"; name: string; unit: string; productCode: string };

function suggestedLedgerGroup(name: string, voucherType: string): string {
  const normalized = name.toLowerCase();
  if (/\b(cgst|sgst|igst|tax)\b/.test(normalized)) return "Duties & Taxes";
  if (/\bdiscount\b/.test(normalized)) {
    return voucherType.toLowerCase().includes("purchase") ? "Indirect Incomes" : "Indirect Expenses";
  }
  if (/\b(round|rounding|rounded)\b/.test(normalized)) return "Indirect Expenses";
  if (/\b(purchase|purchases)\b/.test(normalized)) return "Purchase Accounts";
  if (/\bsales?\b/.test(normalized)) return "Sales Accounts";
  const type = voucherType.toLowerCase();
  if (type.includes("purchase") || type.includes("debit note")) return "Sundry Creditors";
  if (type.includes("sales") || type.includes("credit note")) return "Sundry Debtors";
  return "";
}

function collectMissingMasters(vouchers: ImportPreview["vouchers"]): MissingMaster[] {
  const missing = new Map<string, MissingMaster>();
  const productCodes = new Map<string, Set<string>>();
  for (const voucher of vouchers) {
    for (const error of voucher.errors) {
      const defaultLedger = error.match(/^No default ledger matched (.+) in Tally/);
      if (defaultLedger) {
        const choiceText = defaultLedger[1];
        if (!choiceText) continue;
        for (const match of choiceText.matchAll(/'([^']+)'/g)) {
          const name = match[1];
          if (!name) continue;
          missing.set(`ledger:${name.toLowerCase()}`, {
            kind: "ledger",
            name,
            parentGroup: suggestedLedgerGroup(name, voucher.voucher_type),
          });
        }
        continue;
      }

      const ledger = error.match(/^Ledger '([^']+)' does not exist in Tally/);
      const ledgerName = ledger?.[1];
      if (ledgerName) {
        missing.set(`ledger:${ledgerName.toLowerCase()}`, {
          kind: "ledger",
          name: ledgerName,
          parentGroup: suggestedLedgerGroup(ledgerName, voucher.voucher_type),
        });
        continue;
      }

      const stockItem = error.match(/^Stock item '([^']+)' does not exist in Tally/);
      const stockItemName = stockItem?.[1];
      if (stockItemName) {
        const item = voucher.inventory.find((line) => line.stock_item.toLowerCase() === stockItemName.toLowerCase());
        missing.set(`stock-item:${stockItemName.toLowerCase()}`, {
          kind: "stock-item",
          name: stockItemName,
          unit: item?.unit ?? "",
          productCode: "",
        });
        const code = item?.hsn_code.trim();
        if (code) {
          const key = stockItemName.toLowerCase();
          const codes = productCodes.get(key) ?? new Set<string>();
          codes.add(code);
          productCodes.set(key, codes);
        }
      }
    }
  }
  for (const [key, master] of missing) {
    if (master.kind !== "stock-item") continue;
    const codes = productCodes.get(master.name.toLowerCase());
    if (codes?.size === 1) master.productCode = [...codes][0] ?? "";
    else if (codes && codes.size > 1) {
      master.productCode = "";
      missing.set(key, master);
    }
  }
  return [...missing.values()];
}

const REPORTS = [
  ["daybook", "Daybook"],
  ["sales-register", "Sales register"],
  ["purchase-register", "Purchase register"],
  ["trial-balance", "Trial balance"],
  ["profit-loss", "Profit & loss"],
  ["balance-sheet", "Balance sheet"],
  ["ledger", "Ledger statement"],
  ["receivables", "Receivables"],
  ["payables", "Payables"],
  ["stock-summary", "Stock summary"],
  ["stock-valuation", "Stock valuation"],
] as const;

function documentKind(path: string): string {
  if (path === "/documents/pdf") return "pdf";
  if (path === "/documents/xml-import") return "xml";
  if (path === "/documents/excel-import" || path === "/documents/csv-import") return "excel";
  if (path === "/documents/scanner") return "invoice";
  if (path === "/documents/exports") return "export";
  return "";
}

function titleFor(path: string): string {
  if (path === "/documents/pdf") return "PDF uploads";
  if (path === "/documents/xml-import") return "XML import";
  if (path === "/documents/excel-import") return "Excel import";
  if (path === "/documents/csv-import") return "CSV import";
  if (path === "/documents/scanner") return "Invoice scanner";
  if (path === "/documents/exports") return "Export history";
  return "All documents";
}

function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

function formatDate(value: string): string {
  return new Intl.DateTimeFormat(undefined, { dateStyle: "medium", timeStyle: "short" }).format(new Date(value));
}

function isPdfImport(document: DocumentRecord): boolean {
  return (document.kind === "pdf" || document.kind === "invoice") && /\.pdf$/i.test(document.filename);
}

export function DocumentCenterView({ path }: { path: string }) {
  const { active, isPending: companiesPending, isError: companiesError } = useActiveCompany();
  const companyId = active?.id ?? null;
  const kind = documentKind(path);
  const title = titleFor(path);
  const [search, setSearch] = useState("");
  const [appliedSearch, setAppliedSearch] = useState("");
  const [offset, setOffset] = useState(0);
  const [selectedDocument, setSelectedDocument] = useState<DocumentRecord | null>(null);

  if (companiesPending) return <Skeleton className="h-48 w-full" />;
  if (companiesError) return <p role="alert" className="text-sm text-destructive">Could not load your companies. Refresh the page and try again.</p>;
  if (!companyId) {
    return (
      <Card><CardContent className="space-y-3 p-6">
        <p className="text-sm text-muted-foreground">Select a Tally company before managing its documents.</p>
        <Button asChild variant="outline"><Link href="/companies">Manage companies</Link></Button>
      </CardContent></Card>
    );
  }

  return (
    <div className="space-y-4">
      {path === "/documents" ? (
        <Card>
          <CardHeader>
            <CardTitle>Choose the right upload</CardTitle>
            <CardDescription>Pick a workflow based on the file you have. Bank statements and accounting documents use different import steps.</CardDescription>
          </CardHeader>
          <CardContent className="grid gap-3 sm:grid-cols-2">
            <Link href="/documents/bank-statements" className="rounded-lg border p-4 transition-colors hover:border-primary/50 hover:bg-muted/30">
              <span className="font-semibold">Bank statements</span>
              <span className="mt-1 block text-sm text-muted-foreground">PDF, image, CSV, or Excel statements. Extract transactions, review ledger matches, then approve Payment/Receipt vouchers.</span>
            </Link>
            <Link href="/documents/scanner" className="rounded-lg border p-4 transition-colors hover:border-primary/50 hover:bg-muted/30">
              <span className="font-semibold">Sales or purchase invoices</span>
              <span className="mt-1 block text-sm text-muted-foreground">Use selectable-text PDF invoices, including GST invoices. Choose Sales or Purchase when prompted. Scanned PDFs/images are stored only; OCR is not available.</span>
            </Link>

            <Link href="/documents/excel-import" className="rounded-lg border p-4 transition-colors hover:border-primary/50 hover:bg-muted/30">
              <span className="font-semibold">Excel voucher files</span>
              <span className="mt-1 block text-sm text-muted-foreground">Import a Tally voucher workbook (.xlsx), review the parsed vouchers, then confirm before posting.</span>
            </Link>
            <Link href="/documents/csv-import" className="rounded-lg border p-4 transition-colors hover:border-primary/50 hover:bg-muted/30">
              <span className="font-semibold">CSV voucher files</span>
              <span className="mt-1 block text-sm text-muted-foreground">Import CSV voucher rows and review the parsed vouchers before confirming a post to Tally.</span>
            </Link>

          </CardContent>
        </Card>
      ) : null}
      {path === "/documents/exports" ? <ExportForm companyId={companyId} /> : null}
      {path !== "/documents/exports" ? (
        <UploadForm
          companyId={companyId}
          kind={kind || undefined}
          extension={path === "/documents/csv-import" ? "csv" : path === "/documents/excel-import" ? "xlsx" : undefined}
          path={path}
          onUploaded={setSelectedDocument}
        />
      ) : null}
      <DocumentList
        companyId={companyId}
        kind={kind}
        extension={path === "/documents/csv-import" ? "csv" : path === "/documents/excel-import" ? "xlsx" : undefined}
        title={title}
        search={search}
        appliedSearch={appliedSearch}
        offset={offset}
        selected={selectedDocument}
        onSearchChange={setSearch}
        onSearch={() => { setOffset(0); setAppliedSearch(search.trim()); }}
        onPage={setOffset}
        onSelect={setSelectedDocument}
      />
      {selectedDocument && (selectedDocument.kind === "xml" || selectedDocument.kind === "excel" || isPdfImport(selectedDocument)) ? (
        <ImportPreviewPanel
          key={selectedDocument.id}
          companyId={companyId}
          document={selectedDocument}
          onClose={() => setSelectedDocument(null)}
        />
      ) : null}
    </div>
  );
}

export function VoucherImportSection({
  companyId,
  voucherType,
  title,
  compact = false,
}: {
  companyId: string;
  voucherType: "journal" | "sales" | "purchase" | "credit-note" | "debit-note";
  title: string;
  compact?: boolean;
}) {
  const [selectedDocument, setSelectedDocument] = useState<DocumentRecord | null>(null);
  const pdfVoucherType = voucherType === "sales" ? "Sales" : voucherType === "purchase" ? "Purchase" : undefined;
  const acceptsInvoicePdf = pdfVoucherType !== undefined;
  const acceptedFiles = acceptsInvoicePdf ? ".xlsx,.pdf" : ".xlsx";

  return (
    <div className="space-y-4">
      <UploadForm
        companyId={companyId}
        kind={acceptsInvoicePdf ? undefined : "excel"}
        extension={acceptsInvoicePdf ? undefined : "xlsx"}
        fileAccept={acceptedFiles}
        path="/documents/excel-import"
        title={`Upload ${title.toLowerCase()} from ${acceptsInvoicePdf ? "Excel or PDF" : "Excel"}`}
        voucherType={voucherType}
        pdfVoucherType={pdfVoucherType}
        compact={compact}
        onUploaded={setSelectedDocument}
      />
      {selectedDocument ? (
        <ImportPreviewPanel
          key={selectedDocument.id}
          companyId={companyId}
          document={selectedDocument}
          defaultPdfVoucherType={pdfVoucherType}
          onClose={() => setSelectedDocument(null)}
        />
      ) : null}
    </div>
  );
}

function UploadForm({
  companyId,
  kind,
  extension,
  path,
  title,
  voucherType,
  pdfVoucherType,
  fileAccept,
  compact = false,
  onUploaded,
}: {
  companyId: string;
  kind?: string;
  extension?: string;
  path: string;
  title?: string;
  voucherType?: "journal" | "sales" | "purchase" | "credit-note" | "debit-note";
  pdfVoucherType?: "Sales" | "Purchase";
  fileAccept?: string;
  compact?: boolean;
  onUploaded: (document: DocumentRecord) => void;
}) {
  const upload = useUploadDocument(companyId);
  const billing = useBilling();
  const queryClient = useQueryClient();
  const [file, setFile] = useState<File | null>(null);
  const [inputKey, setInputKey] = useState(0);
  const canUpload = hasUploadAccess(billing.data?.status, billing.data?.expires_at);

  const accept = fileAccept ?? (kind === "pdf"
    ? ".pdf"
    : kind === "xml"
      ? ".xml"
      : extension === "csv"
        ? ".csv"
        : extension === "xlsx"
          ? ".xlsx"
          : kind === "excel"
            ? ".xlsx,.csv"
          : kind === "invoice"
            ? ".pdf,.png,.jpg,.jpeg"
            : ".pdf,.png,.jpg,.jpeg,.xml,.xlsx,.csv");

  const submit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (!file) return;
    upload.mutate({ file, kind }, {
      onSuccess: (document) => {
        setFile(null);
        setInputKey((key) => key + 1);
        void queryClient.invalidateQueries({ queryKey: ["companies", companyId, "documents"] });
        if (document.kind === "xml" || document.kind === "excel" || isPdfImport(document)) onUploaded(document);
      },
    });
  };

  const formContent = (
    <>
      {!compact ? (
        <CardHeader>
        <CardTitle>
          {title ?? (path === "/documents/scanner"
            ? "Add an invoice file"
            : path === "/documents/csv-import"
              ? "Upload a CSV file"
              : path === "/documents/excel-import"
                ? "Upload an Excel workbook"
                : kind === "xml" || kind === "excel"
                  ? "Upload an import file"
                  : "Upload a document")}
        </CardTitle>
        {path === "/documents/scanner" ? (
          <CardDescription>Upload a selectable-text sales or purchase invoice PDF, including GST invoices, to preview its voucher. Scanned PDFs and images can be stored but are not OCR-processed. GST returns/GSTR files are not supported here.</CardDescription>
        ) : kind === "pdf" ? (
          <CardDescription>Store PDFs privately. Selectable-text invoice PDFs can be previewed and imported; scanned PDFs and images are not OCR-processed.</CardDescription>
        ) : kind === "xml" || (kind === "excel" && extension !== "csv") ? (
          <CardDescription>
            {kind === "xml" ? "Upload Tally-exported voucher XML (not GST return/GSTR XML)." : "Upload a Tally voucher workbook and review the parsed vouchers before posting. Invalid vouchers are never posted."}
          </CardDescription>
        ) : extension === "csv" ? (
          <CardDescription>Upload CSV voucher rows, review the parsed vouchers, then confirm before posting. This is not for bank statements or GST return files.</CardDescription>
        ) : (
          <CardDescription>Files are stored privately for this company and can be downloaded or removed later.</CardDescription>
        )}
        </CardHeader>
      ) : null}
      <div className={compact ? "space-y-2" : "p-6 pt-0"}>
        {!compact ? (
          <p className="mb-3 text-xs text-muted-foreground">
            Uploaded files are automatically deleted after 24 hours. Generated exports are retained.
          </p>
        ) : (
          <p className="text-xs text-muted-foreground">
            {fileAccept?.includes(".pdf")
              ? "Upload Excel vouchers or selectable-text invoice PDFs. Scanned PDFs need OCR before import. Files are deleted after 24 hours."
              : "Upload and review vouchers from Excel. Files are deleted after 24 hours."}
          </p>
        )}
        {billing.isError ? (
          <p role="alert" className="mb-3 text-sm text-destructive">Could not verify your subscription, so uploads are disabled. {describeError(billing.error)}</p>
        ) : !billing.isPending && !canUpload ? (
          <p role="status" className="mb-3 text-sm text-warning">
            An active free trial or subscription is required to upload files. <Link className="underline" href="/subscription">Go to Billing &amp; Subscription</Link> to renew.
          </p>
        ) : null}
        <form onSubmit={submit} className="flex flex-wrap items-end gap-2">
          <label className="grid min-w-48 flex-1 gap-1 text-xs text-muted-foreground">
            File
            <Input key={inputKey} type="file" accept={accept} onChange={(event) => setFile(event.target.files?.[0] ?? null)} disabled={!canUpload} required />
          </label>
          <Button type="submit" size={compact ? "sm" : "default"} disabled={!canUpload || !file || upload.isPending}>
            <FileUp /> {upload.isPending ? "Uploading…" : "Upload"}
          </Button>
          {path === "/documents" || path === "/documents/excel-import" ? (
            <TemplateDownloadMenu section="vouchers" />
          ) : voucherType ? (
            <TemplateDownloadMenu section="vouchers" voucherType={voucherType} />
          ) : null}
          {kind === "excel" || kind === "invoice" || path === "/documents/pdf" || pdfVoucherType ? (
            <ImportTemplateEditor
              companyId={companyId}
              kind="invoice"
              fileAccept={fileAccept?.includes(".pdf")
                ? fileAccept
                : kind === "invoice" || path === "/documents/pdf" ? ".pdf" : ".csv,.xlsx"}
            />
          ) : null}
        </form>
        {upload.isError ? <p role="alert" className="mt-2 text-sm text-destructive">{describeError(upload.error)}</p> : null}
      </div>
    </>
  );

  if (compact) return formContent;

  return (
    <Card>
      {formContent}
    </Card>
  );
}

function ExportForm({ companyId }: { companyId: string }) {
  const create = useCreateExport(companyId);
  const [report, setReport] = useState<ExportRequest["report"]>("daybook");
  const [from, setFrom] = useState("");
  const [to, setTo] = useState("");
  const [ledger, setLedger] = useState("");

  const isAsOn = report === "balance-sheet" || report === "receivables" || report === "payables" || report.startsWith("stock-");
  const submit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const body: ExportRequest = { report, hide_zero: true };
    if (isAsOn && to) body.as_on = to;
    if (!isAsOn && from) body.from_date = from;
    if (!isAsOn && to) body.to_date = to;
    if (report === "ledger") body.ledger = ledger.trim();
    create.mutate(body);
  };

  return (
    <Card>
      <CardHeader>
        <CardTitle>Create a CSV export</CardTitle>
        <CardDescription>Exports are generated from the selected company’s live Tally data and saved in Export History.</CardDescription>
      </CardHeader>
      <CardContent>
        <form onSubmit={submit} className="flex flex-wrap items-end gap-3">
          <label className="grid gap-1 text-xs text-muted-foreground">
            Report
            <select className="h-9 rounded-md border border-input bg-surface px-3 text-sm" value={report} onChange={(event) => setReport(event.target.value as ExportRequest["report"])}>
              {REPORTS.map(([value, label]) => <option key={value} value={value}>{label}</option>)}
            </select>
          </label>
          {isAsOn ? (
            <label className="grid gap-1 text-xs text-muted-foreground">As on<Input type="date" value={to} onChange={(event) => setTo(event.target.value)} /></label>
          ) : (
            <>
              <label className="grid gap-1 text-xs text-muted-foreground">From<Input type="date" value={from} onChange={(event) => setFrom(event.target.value)} /></label>
              <label className="grid gap-1 text-xs text-muted-foreground">To<Input type="date" value={to} onChange={(event) => setTo(event.target.value)} /></label>
            </>
          )}
          {report === "ledger" ? (
            <label className="grid min-w-48 flex-1 gap-1 text-xs text-muted-foreground">
              Ledger
              <Input value={ledger} onChange={(event) => setLedger(event.target.value)} required />
            </label>
          ) : null}
          <Button type="submit" disabled={create.isPending}>{create.isPending ? "Generating…" : "Generate CSV"}</Button>
        </form>
        {create.isError ? <p role="alert" className="mt-3 text-sm text-destructive">{describeError(create.error)}</p> : null}
        {create.isSuccess ? <p role="status" className="mt-3 text-sm text-success">Created {create.data.filename}. Find it in the history below.</p> : null}
      </CardContent>
    </Card>
  );
}

function DocumentList({
  companyId,
  kind,
  extension,
  title,
  search,
  appliedSearch,
  offset,
  selected,
  onSearchChange,
  onSearch,
  onPage,
  onSelect,
}: {
  companyId: string;
  kind: string;
  extension?: string;
  title: string;
  search: string;
  appliedSearch: string;
  offset: number;
  selected: DocumentRecord | null;
  onSearchChange: (value: string) => void;
  onSearch: () => void;
  onPage: (offset: number) => void;
  onSelect: (document: DocumentRecord | null) => void;
}) {
  const list = useDocuments(companyId, kind, appliedSearch, offset, extension);
  const remove = useDeleteDocument(companyId);
  const update = useUpdateDocument(companyId);
  const [toDelete, setToDelete] = useState<DocumentRecord | null>(null);
  const [toEdit, setToEdit] = useState<DocumentRecord | null>(null);

  return (
    <>
      <Card>
        <CardHeader>
          <CardTitle>{title}</CardTitle>
          <CardDescription>{list.data ? `${list.data.total} file(s)` : "Files uploaded for the selected company."}</CardDescription>
        </CardHeader>
        <CardContent className="space-y-4">
          <form onSubmit={(event) => { event.preventDefault(); onSearch(); }} className="flex gap-2">
            <Input value={search} onChange={(event) => onSearchChange(event.target.value)} placeholder="Search filenames" aria-label="Search filenames" />
            <Button type="submit" variant="outline">Search</Button>
          </form>
          {list.isPending ? <Skeleton className="h-28" /> : null}
          {list.isError ? <ErrorState error={list.error} onRetry={() => void list.refetch()} /> : null}
          {list.isSuccess && list.data.items.length === 0 ? (
            <EmptyState title="No documents found" description="Upload a file above or change the search filter." />
          ) : null}
          {list.isSuccess && list.data.items.length > 0 ? (
            <div className="overflow-x-auto">
              <table className="w-full min-w-[640px] text-left text-sm">
                <thead className="border-b bg-muted/50 text-xs text-muted-foreground">
                  <tr>
                    <th scope="col" className="px-3 py-2.5 font-medium">File</th>
                    <th scope="col" className="px-3 py-2.5 font-medium">Type</th>
                    <th scope="col" className="px-3 py-2.5 font-medium">Size</th>
                    <th scope="col" className="px-3 py-2.5 font-medium">Added</th>
                    <th scope="col" className="px-3 py-2.5 text-right font-medium">Actions</th>
                  </tr>
                </thead>
                <tbody className="divide-y">
                  {list.data.items.map((document) => {
                    const downloadUrl = `${API_URL}/api/v1/companies/${companyId}/documents/${document.id}/download`;
                    const importable = document.kind === "xml" || document.kind === "excel" || isPdfImport(document);
                    return (
                      <tr key={document.id} className={selected?.id === document.id ? "bg-accent/30" : ""}>
                        <td className="max-w-72 px-3 py-3">
                          <p className="truncate font-medium" title={document.filename}>{document.filename}</p>
                          {document.note ? <p className="truncate text-xs text-muted-foreground">{document.note}</p> : null}
                          {document.meta.report ? <p className="text-xs text-muted-foreground">{String(document.meta.report)}</p> : null}
                        </td>
                        <td className="px-3 py-3"><Badge variant="neutral">{document.kind}</Badge></td>
                        <td className="px-3 py-3 text-muted-foreground">{formatBytes(document.size_bytes)}</td>
                        <td className="px-3 py-3 text-muted-foreground">{formatDate(document.created_at)}</td>
                        <td className="px-3 py-3">
                          <div className="flex justify-end gap-1">
                            {importable ? (
                              <Button variant="ghost" size="sm" onClick={() => onSelect(selected?.id === document.id ? null : document)} aria-label={`Preview ${document.filename}`}>
                                <Eye /> Preview
                              </Button>
                            ) : null}
                            <Button asChild variant="ghost" size="icon" aria-label={`Download ${document.filename}`}>
                              <a href={downloadUrl} download={document.filename}><Download /></a>
                            </Button>
                            <Button variant="ghost" size="icon" onClick={() => setToEdit(document)} aria-label={`Edit details for ${document.filename}`}>
                              <Pencil />
                            </Button>
                            <Button variant="ghost" size="icon" onClick={() => setToDelete(document)} aria-label={`Delete ${document.filename}`}>
                              <Trash2 />
                            </Button>
                          </div>
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          ) : null}
          {list.isSuccess ? (
            <div className="flex items-center justify-between text-sm text-muted-foreground">
              <span>{list.data.total ? `${offset + 1}–${Math.min(offset + list.data.items.length, list.data.total)} of ${list.data.total}` : "0 files"}</span>
              <div className="flex gap-2">
                <Button variant="outline" size="sm" disabled={offset === 0 || list.isFetching} onClick={() => onPage(Math.max(0, offset - DOCUMENTS_PAGE_SIZE))}>Previous</Button>
                <Button variant="outline" size="sm" disabled={offset + DOCUMENTS_PAGE_SIZE >= list.data.total || list.isFetching} onClick={() => onPage(offset + DOCUMENTS_PAGE_SIZE)}>Next</Button>
              </div>
            </div>
          ) : null}
          {remove.isError ? <p role="alert" className="text-sm text-destructive">{describeError(remove.error)}</p> : null}
        </CardContent>
      </Card>
      <ConfirmDialog
        open={Boolean(toDelete)}
        title="Delete this document?"
        description={`Permanently remove ${toDelete?.filename ?? "this file"} from this company’s document storage.`}
        confirmLabel="Delete document"
        destructive
        pending={remove.isPending}
        error={remove.error}
        onClose={() => setToDelete(null)}
        onConfirm={() => {
          if (!toDelete) return;
          remove.mutate(toDelete.id, {
            onSuccess: () => {
              if (selected?.id === toDelete.id) onSelect(null);
              setToDelete(null);
            },
          });
        }}
      />
      {toEdit ? (
        <DocumentMetadataDialog
          document={toEdit}
          pending={update.isPending}
          error={update.error}
          onClose={() => { setToEdit(null); update.reset(); }}
          onSave={(body) => update.mutate(
            { id: toEdit.id, body },
            { onSuccess: () => setToEdit(null) },
          )}
        />
      ) : null}
    </>
  );
}

function DocumentMetadataDialog({
  document,
  pending,
  error,
  onClose,
  onSave,
}: {
  document: DocumentRecord;
  pending: boolean;
  error: unknown;
  onClose: () => void;
  onSave: (body: Record<string, unknown>) => void;
}) {
  const [filename, setFilename] = useState(document.filename);
  const [note, setNote] = useState(document.note ?? "");
  const [category, setCategory] = useState(String(document.meta.category ?? ""));
  const [tags, setTags] = useState(Array.isArray(document.meta.tags) ? document.meta.tags.join(", ") : "");

  return (
    <Dialog open title="Edit document details" onClose={onClose} description="Renaming keeps the original file extension. Tags and category are document metadata.">
      <form className="space-y-3" onSubmit={(event) => {
        event.preventDefault();
        onSave({
          filename: filename.trim(),
          note: note.trim() || null,
          category: category.trim(),
          tags: tags.split(",").map((tag) => tag.trim()).filter(Boolean),
        });
      }}>
        <label className="grid gap-1 text-xs text-muted-foreground">Filename<Input value={filename} onChange={(e) => setFilename(e.target.value)} maxLength={255} required /></label>
        <label className="grid gap-1 text-xs text-muted-foreground">Note<Input value={note} onChange={(e) => setNote(e.target.value)} maxLength={1000} /></label>
        <label className="grid gap-1 text-xs text-muted-foreground">Category<Input value={category} onChange={(e) => setCategory(e.target.value)} maxLength={100} /></label>
        <label className="grid gap-1 text-xs text-muted-foreground">Tags (comma-separated)<Input value={tags} onChange={(e) => setTags(e.target.value)} placeholder="invoice, tax, 2026" /></label>
        <FormError error={error} />
        <div className="flex justify-end gap-2">
          <Button type="button" variant="outline" onClick={onClose} disabled={pending}>Cancel</Button>
          <Button type="submit" disabled={pending}>{pending ? "Saving…" : "Save details"}</Button>
        </div>
      </form>
    </Dialog>
  );
}

function ImportPreviewPanel({
  companyId,
  document,
  defaultPdfVoucherType,
  onClose,
}: {
  companyId: string;
  document: DocumentRecord;
  defaultPdfVoucherType?: "Sales" | "Purchase";
  onClose: () => void;
}) {
  const [checkTally, setCheckTally] = useState(false);
  const [sourceCompanyGstin, setSourceCompanyGstin] = useState("");
  const [targetCompanyId, setTargetCompanyId] = useState("");
  const [salesPartyLedger, setSalesPartyLedger] = useState("");
  const [pdfVoucherType, setPdfVoucherType] = useState(defaultPdfVoucherType ?? "");
  const [templateId, setTemplateId] = useState("");
  const templates = useImportTemplates(companyId, "invoice");
  const fileFormat = /\.pdf$/i.test(document.filename) ? "pdf" : "spreadsheet";
  const matchingTemplates = useMemo(
    () => templates.data?.filter((template) => template.file_format === fileFormat) ?? [],
    [templates.data, fileFormat],
  );
  const pdfImport = isPdfImport(document);
  const companies = useCompanies();
  const sourceCompanyTarget = companies.data?.find((company) => company.id === companyId);
  const compatibleCompanies = useMemo(() => (companies.data ?? []).filter((company) =>
    !sourceCompanyTarget || company.connector_id === sourceCompanyTarget.connector_id,
  ), [companies.data, sourceCompanyTarget]);
  const preview = useImportPreview(companyId, document.id, checkTally, {
    targetCompanyId: targetCompanyId || companyId,
    sourceCompanyGstin: sourceCompanyGstin || undefined,
    salesPartyLedger: salesPartyLedger || undefined,
    voucherType: pdfImport ? pdfVoucherType || undefined : undefined,
    templateId: templateId || undefined,
  });
  const post = usePostDocumentImport(companyId, document.id);
  const targetLedgers = useLedgers(targetCompanyId || companyId);
  const ledgerGroups = useLedgerGroups(companyId);
  const [confirmPost, setConfirmPost] = useState(false);
  const [ledgerToCreate, setLedgerToCreate] = useState<Extract<MissingMaster, { kind: "ledger" }> | null>(null);
  const [stockItemToCreate, setStockItemToCreate] = useState<Extract<MissingMaster, { kind: "stock-item" }> | null>(null);
  const [masterFeedback, setMasterFeedback] = useState<string | null>(null);
  const data = preview.data;
  const sourceCompanies = data?.source_companies ?? [];
  const selectedSource = sourceCompanies.find((source) => source.gstin === sourceCompanyGstin);
  const selectedTarget = compatibleCompanies.find((company) => company.id === (targetCompanyId || companyId));
  const missingMasters = data?.checked_against_tally ? collectMissingMasters(data.vouchers) : [];

  useEffect(() => {
    if (templateId && !matchingTemplates.some((template) => template.id === templateId)) {
      setTemplateId("");
    }
  }, [templateId, matchingTemplates]);

  useEffect(() => {
    if (!sourceCompanies.length) return;
    if (!sourceCompanyGstin || !sourceCompanies.some((source) => source.gstin === sourceCompanyGstin)) {
      const source = sourceCompanies[0];
      if (!source) return;
      setSourceCompanyGstin(source.gstin);
      const match = compatibleCompanies.find((company) =>
        (source.gstin && company.gstin?.toLowerCase() === source.gstin.toLowerCase()) ||
        company.name.toLowerCase() === source.name.toLowerCase(),
      );
      setTargetCompanyId(match?.id ?? "");
      setSalesPartyLedger("");
      setCheckTally(false);
    }
  }, [sourceCompanies, compatibleCompanies, sourceCompanyGstin]);

  function onMasterResult(result: MutationResult, what: string) {
    if (result.status === "SUCCEEDED") {
      setMasterFeedback(`${what} succeeded. Refreshing the Tally check.`);
    } else if (result.status === "UNCERTAIN") {
      setMasterFeedback(`${what} has an uncertain result. Check Jobs & Activity before retrying.`);
    } else {
      setMasterFeedback(`${what} failed: ${result.error ?? "Tally did not create the master."}`);
    }
    void preview.refetch();
  }

  return (
    <>
      <Card>
        <CardHeader>
          <CardTitle>Import preview: {document.filename}</CardTitle>
          <CardDescription>Review parsed voucher lines carefully. Only valid vouchers can be sent to Tally.</CardDescription>
        </CardHeader>
        <CardContent className="space-y-4">
          <div className="flex flex-wrap gap-2">
            <Button
              variant="outline"
              onClick={() => setCheckTally(true)}
              disabled={preview.isFetching || (sourceCompanies.length > 0 && !targetCompanyId)}
            >
              {preview.isFetching ? "Checking against Tally…" : checkTally ? "Refresh Tally check" : "Check ledgers against Tally"}
            </Button>
            <Button variant="ghost" onClick={onClose}>Close preview</Button>
          </div>
          {pdfImport ? (
            <label className="grid max-w-xl gap-1 text-sm">
              Import this invoice as
              <select
                className="h-9 rounded-md border border-input bg-background px-3"
                value={pdfVoucherType}
                onChange={(event) => {
                  setPdfVoucherType(event.target.value);
                  setCheckTally(false);
                }}
              >
                <option value="">Determine from selected Tally company's GSTIN</option>
                <option value="Sales">Sales (the selected company issued this invoice)</option>
                <option value="Purchase">Purchase (the selected company received this invoice)</option>
              </select>
              <span className="text-xs text-muted-foreground">
                If the company GSTIN does not match either invoice party, choose Sales or Purchase explicitly.
              </span>
            </label>
          ) : null}
          {matchingTemplates.length ? (
            <label className="grid max-w-xl gap-1 text-sm">
              Import format
              <select
                className="h-9 rounded-md border border-input bg-background px-3"
                value={templateId}
                onChange={(event) => {
                  setTemplateId(event.target.value);
                  setCheckTally(false);
                }}
              >
                <option value="">Use automatic format detection</option>
                {matchingTemplates.map((template) => (
                  <option key={template.id} value={template.id}>
                    {template.name} ({template.file_format === "pdf" ? "PDF text" : "CSV / Excel"})
                  </option>
                ))}
              </select>
            </label>
          ) : null}
          {sourceCompanies.length ? (
            <section className="grid gap-3 rounded-md border p-3 md:grid-cols-2" aria-label="Map workbook business to Tally company">
              <label className="grid gap-1 text-sm">
                Workbook business
                <select
                  className="h-9 rounded-md border border-input bg-background px-3"
                  value={sourceCompanyGstin}
                  onChange={(event) => {
                    const gstin = event.target.value;
                    const source = sourceCompanies.find((item) => item.gstin === gstin);
                    setSourceCompanyGstin(gstin);
                    const match = compatibleCompanies.find((company) =>
                      (gstin && company.gstin?.toLowerCase() === gstin.toLowerCase()) ||
                      company.name.toLowerCase() === source?.name.toLowerCase(),
                    );
                    setTargetCompanyId(match?.id ?? "");
                    setSalesPartyLedger("");
                    setCheckTally(false);
                  }}
                >
                  <option value="">Select a workbook business</option>
                  {sourceCompanies.map((source) => (
                    <option key={source.gstin || source.name} value={source.gstin}>
                      {source.name || "Unnamed business"}{source.gstin ? ` · ${source.gstin}` : ""}
                    </option>
                  ))}
                </select>
              </label>
              <label className="grid gap-1 text-sm">
                Post into existing Tally company
                <select
                  className="h-9 rounded-md border border-input bg-background px-3"
                  value={targetCompanyId}
                  onChange={(event) => {
                    setTargetCompanyId(event.target.value);
                    setSalesPartyLedger("");
                    setCheckTally(false);
                  }}
                >
                  <option value="">Choose an existing company</option>
                  {compatibleCompanies.map((company) => (
                    <option key={company.id} value={company.id}>{company.display_name || company.name}</option>
                  ))}
                </select>
              </label>
              {selectedSource && !targetCompanyId ? (
                <p className="text-sm text-warning md:col-span-2">
                  No discovered company matched this business automatically. Create or open it in Tally, then use{" "}
                  <Link className="underline" href="/companies">Discover from Tally</Link>; or choose another existing Tally company above.
                </p>
              ) : null}
              {selectedSource && targetCompanyId && selectedTarget &&
                sourceCompanyTarget?.id !== selectedTarget.id &&
                selectedTarget.gstin?.toLowerCase() !== selectedSource.gstin.toLowerCase() &&
                selectedTarget.name.toLowerCase() !== selectedSource.name.toLowerCase() ? (
                  <p className="text-sm text-warning md:col-span-2">
                    You selected a different existing Tally company. The workbook business will be mapped to {selectedTarget.display_name || selectedTarget.name}; no company will be created automatically.
                  </p>
                ) : null}
              {data?.vouchers.some((voucher) => voucher.requires_party_ledger) ? (
                <label className="grid gap-1 text-sm md:col-span-2">
                  B2C sales party ledger
                  <select
                    className="h-9 rounded-md border border-input bg-background px-3"
                    value={salesPartyLedger}
                    onChange={(event) => { setSalesPartyLedger(event.target.value); setCheckTally(false); }}
                    disabled={targetLedgers.isPending || targetLedgers.isError}
                  >
                    <option value="">Select a Tally party ledger</option>
                    {(targetLedgers.data?.ledgers ?? []).map((ledger) => (
                      <option key={ledger.id} value={ledger.name}>{ledger.name}</option>
                    ))}
                  </select>
                </label>
              ) : null}
              {targetLedgers.isError && selectedSource && targetCompanyId ? (
                <p role="alert" className="text-sm text-destructive md:col-span-2">Could not load ledgers from the selected Tally company.</p>
              ) : null}
            </section>
          ) : null}
          {preview.isPending ? <Skeleton className="h-20" /> : null}
          {preview.isError ? <ErrorState error={preview.error} onRetry={() => void preview.refetch()} /> : null}
          {data ? (
            <>
              <div className="flex flex-wrap gap-2 text-sm">
                <Badge variant="success">{data.valid_count} valid</Badge>
                <Badge variant={data.error_count ? "destructive" : "neutral"}>{data.error_count} with errors</Badge>
                <Badge variant="neutral">{data.posted_count} posted</Badge>
                {data.checked_against_tally ? <Badge variant="primary">Checked against Tally</Badge> : null}
              </div>
              {data.warnings.map((warning) => <p key={warning} className="text-sm text-warning">{warning}</p>)}
              {masterFeedback ? <p role="status" className="text-sm text-muted-foreground">{masterFeedback}</p> : null}
              {missingMasters.length ? (
                <section className="rounded-md border border-warning/40 bg-warning/5 p-3" aria-label="Create missing Tally masters">
                  <h3 className="text-sm font-medium">Create missing masters in Tally</h3>
                  <p className="mt-1 text-xs text-muted-foreground">Choose a missing ledger or stock item to create. Review its group and unit before saving.</p>
                  <ul className="mt-3 grid gap-2 sm:grid-cols-2">
                    {missingMasters.map((master) => (
                      <li key={`${master.kind}:${master.name}`} className="flex flex-wrap items-center justify-between gap-2 rounded border bg-card p-2 text-sm">
                        <span className="break-all">{master.name}</span>
                        <Button
                          size="sm"
                          variant="outline"
                          onClick={() => {
                            setMasterFeedback(null);
                            if (master.kind === "ledger") setLedgerToCreate(master);
                            else setStockItemToCreate(master);
                          }}
                        >
                          Create {master.kind === "ledger" ? "ledger" : "stock item"}
                        </Button>
                      </li>
                    ))}
                  </ul>
                </section>
              ) : null}
              {data.vouchers.length ? (
                <div className="max-h-[28rem] space-y-3 overflow-y-auto">
                  {data.vouchers.map((voucher) => (
                    <div key={voucher.index} className="rounded-md border p-3">
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <p className="text-sm font-medium">{voucher.voucher_type} · {voucher.reference} · {voucher.date ?? "No date"}</p>
                        <Badge variant={voucher.errors.length ? "destructive" : voucher.posting?.status === "SUCCEEDED" ? "success" : "neutral"}>
                          {voucher.posting?.status ?? (voucher.errors.length ? "Needs review" : "Ready")}
                        </Badge>
                      </div>
                      <p className="mt-1 text-xs text-muted-foreground">
                        {voucher.party ? `${voucher.party} · ` : ""}{voucher.narration || "No narration"} ·
                        {voucher.invoice_total !== undefined && voucher.invoice_total !== null
                          ? ` Invoice total ${voucher.invoice_total} · Voucher debits ${voucher.total}`
                          : ` Total ${voucher.total}`}
                      </p>
                      {voucher.gstin || voucher.place_of_supply || voucher.original_reference ? (
                        <p className="mt-1 text-xs text-muted-foreground">
                          {voucher.gstin ? `GSTIN ${voucher.gstin} · ` : ""}
                          {voucher.place_of_supply ? `${voucher.place_of_supply} · ` : ""}
                          {voucher.original_reference ? `Original invoice ${voucher.original_reference}${voucher.original_date ? ` (${voucher.original_date})` : ""}` : ""}
                        </p>
                      ) : null}
                      <ul className="mt-2 grid gap-1 text-xs sm:grid-cols-2">
                        {voucher.lines.map((line, index) => <li key={`${line.ledger}-${index}`}>{line.ledger}: {line.amount} {line.side}</li>)}
                      </ul>
                      {voucher.inventory.length ? (
                        <ul className="mt-2 grid gap-1 text-xs sm:grid-cols-2">
                          {voucher.inventory.map((item, index) => (
                            <li key={`${item.stock_item}-${index}`}>
                              {item.stock_item}: {item.quantity} {item.unit} × {item.rate} · {item.amount}
                              {item.hsn_code ? ` · HSN ${item.hsn_code}` : ""}
                              {item.gst_rate !== null ? ` · GST ${item.gst_rate}%` : ""}
                            </li>
                          ))}
                        </ul>
                      ) : null}
                      {voucher.errors.map((error) => <p key={error} className="mt-1 text-xs text-destructive">{error}</p>)}
                      {voucher.posting?.error ? <p className="mt-1 text-xs text-destructive">{voucher.posting.error}</p> : null}
                    </div>
                  ))}
                </div>
              ) : <p className="text-sm text-muted-foreground">No vouchers were found in this file.</p>}
              <Button
                onClick={() => {
                  if (!data.checked_against_tally) {
                    setCheckTally(true);
                    return;
                  }
                  setConfirmPost(true);
                }}
                disabled={!data.valid_count || preview.isFetching || post.isPending ||
                  (sourceCompanies.length > 0 && (!targetCompanyId || !sourceCompanyGstin ||
                    (data.vouchers.some((voucher) => voucher.requires_party_ledger) && !salesPartyLedger)))}
              >
                {post.isPending
                  ? "Posting…"
                  : !data.checked_against_tally
                    ? preview.isFetching ? "Checking against Tally…" : "Check Tally to enable posting"
                    : "Post valid vouchers to Tally"}
              </Button>
              {!data.checked_against_tally ? <p className="text-xs text-muted-foreground">This checks ledger and voucher-type names first; click again to confirm posting.</p> : null}
              {post.isError ? <p role="alert" className="text-sm text-destructive">{describeError(post.error)}</p> : null}
              {post.isSuccess ? (
                <p role="status" className="text-sm">
                  Posted {post.data.succeeded}; failed {post.data.failed}; uncertain {post.data.uncertain}; remaining {post.data.remaining}.
                  {post.data.uncertain ? " Check Jobs & Activity before retrying uncertain vouchers." : ""}
                </p>
              ) : null}
            </>
          ) : null}
        </CardContent>
      </Card>
      <ConfirmDialog
        open={confirmPost}
        title="Post imported vouchers to Tally?"
        description={`This sends up to 100 valid vouchers from ${document.filename} to ${selectedTarget?.display_name || selectedTarget?.name || "the selected company"}. Review the preview first. Uncertain results must be reconciled, not blindly retried.`}
        confirmLabel="Post vouchers"
        pending={post.isPending}
        error={post.error}
        onClose={() => setConfirmPost(false)}
        onConfirm={() => post.mutate({
          target_company_id: (sourceCompanies.length ? targetCompanyId : companyId) || undefined,
          source_company_gstin: sourceCompanyGstin || undefined,
          sales_party_ledger: salesPartyLedger || undefined,
          voucher_type: pdfImport && pdfVoucherType ? pdfVoucherType : undefined,
          template_id: templateId || undefined,
        }, { onSuccess: () => setConfirmPost(false) })}
      />
      {ledgerToCreate ? (
        <LedgerFormDialog
          companyId={companyId}
          ledger={null}
          open
          groups={ledgerGroups.data?.groups ?? []}
          groupsLoading={ledgerGroups.isPending}
          groupsError={ledgerGroups.error}
          initialName={ledgerToCreate.name}
          initialGroup={ledgerToCreate.parentGroup}
          onClose={() => setLedgerToCreate(null)}
          onResult={(result, what) => {
            setLedgerToCreate(null);
            onMasterResult(result, what);
          }}
        />
      ) : null}
      {stockItemToCreate ? (
        <CatalogMasterDialog
          companyId={companyId}
          endpoint="stock-items"
          title="Stock item"
          master={null}
          open
          initialName={stockItemToCreate.name}
          initialUnit={stockItemToCreate.unit}
          initialProductCode={stockItemToCreate.productCode}
          onClose={() => setStockItemToCreate(null)}
          onResult={(result, what) => {
            setStockItemToCreate(null);
            onMasterResult(result, what);
          }}
        />
      ) : null}
    </>
  );
}
