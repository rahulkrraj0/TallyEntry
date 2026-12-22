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
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { z } from "zod";
import { describeError } from "@/lib/api/errors";
import { apiRequest } from "@/lib/api/client";
import type { MutationResult } from "@/lib/api/schemas";
import { TemplateDownloadMenu } from "./template-download-menu";
import { ImportTemplateEditor } from "@/features/import-templates/import-template-editor";
import { useImportTemplates } from "@/features/import-templates/api";

import { InvoiceOcr } from "./invoice-ocr";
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
  type ImportVoucher,
  type ImportVoucherEdit,
} from "./api";
import { findTallyUnit, type TallyUnitOption } from "./unit-matching";
import { applyPartySelection, applySellerBuyerSelection, buildInvoicePartyOptions, counterpartyRoleLabel } from "./invoice-party";

const DOCUMENTS_PAGE_SIZE = 50;

type MissingMaster =
  | { kind: "ledger"; name: string; parentGroup: string }
  | { kind: "voucher-type"; name: string }
  | { kind: "stock-item"; name: string; unit: string; productCode: string }
  | { kind: "unit"; name: string };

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
      const voucherType = error.match(/^Voucher type '([^']+)' does not exist in Tally/);
      const voucherTypeName = voucherType?.[1];
      if (voucherTypeName) {
        missing.set(`voucher-type:${voucherTypeName.toLowerCase()}`, {
          kind: "voucher-type",
          name: voucherTypeName,
        });
        continue;
      }

      const defaultLedger = error.match(/^No default ledger matched (.+?) (?:in Tally|for the stock item accounting allocation)/);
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
        continue;
      }

      const unit = error.match(/^Unit '([^']+)' does not exist in Tally/);
      const unitName = unit?.[1];
      if (unitName) {
        missing.set(`unit:${unitName.toLowerCase()}`, {
          kind: "unit",
          name: unitName,
        });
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

function isOcrInvoiceImport(document: DocumentRecord): boolean {
  return document.kind === "invoice" && /\.(png|jpe?g|webp)$/i.test(document.filename) ||
    isPdfImport(document) && document.ocr_required !== false;
}

function isInvoiceDocumentImport(document: DocumentRecord): boolean {
  return isPdfImport(document) || document.kind === "invoice" && /\.(png|jpe?g|webp)$/i.test(document.filename);
}

function isInvoiceSpreadsheetImport(document: DocumentRecord): boolean {
  return document.kind === "invoice" && /\.(csv|xlsx|xls)$/i.test(document.filename);
}

function voucherEdit(voucher: ImportVoucher): ImportVoucherEdit {
  return {
    index: voucher.index,
    voucher_type: voucher.voucher_type,
    date: voucher.date,
    reference: voucher.reference,
    narration: voucher.narration,
    party: voucher.party,
    supplier_reference: voucher.supplier_reference,
    gstin: voucher.gstin,
    place_of_supply: voucher.place_of_supply,
    invoice_total: voucher.invoice_total ?? null,
    seller_name: voucher.seller_name,
    buyer_name: voucher.buyer_name,
    lines: voucher.lines.map((line) => ({ ...line })),
    inventory: voucher.inventory.map((item) => ({ ...item })),
  };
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
              <span className="mt-1 block text-sm text-muted-foreground">Import PDF invoices, scanned PDFs/images with automatic OCR, GST 2A/2B Excel B2B invoices, or GSTR-1 CSV sales invoices as editable drafts. Notes and amended invoices need separate review.</span>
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
      {selectedDocument && (selectedDocument.kind === "xml" || selectedDocument.kind === "excel" || isInvoiceDocumentImport(selectedDocument) || isInvoiceSpreadsheetImport(selectedDocument)) ? (
        <ImportPreviewPanel
          key={selectedDocument.id}
          companyId={companyId}
          document={selectedDocument}
          onDocumentUpdate={setSelectedDocument}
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
  const acceptedFiles = acceptsInvoicePdf ? ".xlsx,.pdf,.png,.jpg,.jpeg,.webp" : ".xlsx";

  return (
    <div className="space-y-4">
      <UploadForm
        companyId={companyId}
        kind={acceptsInvoicePdf ? undefined : "excel"}
        extension={acceptsInvoicePdf ? undefined : "xlsx"}
        fileAccept={acceptedFiles}
        path="/documents/excel-import"
        title={`Upload ${title.toLowerCase()} from ${acceptsInvoicePdf ? "Excel, PDF, or image" : "Excel"}`}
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
          onDocumentUpdate={setSelectedDocument}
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
          ? ".xlsx,.xls"
          : kind === "excel"
            ? ".xlsx,.xls,.csv"
          : kind === "invoice"
            ? ".pdf,.png,.jpg,.jpeg,.webp,.xlsx,.xls,.csv"
            : ".pdf,.png,.jpg,.jpeg,.webp,.xml,.xlsx,.csv");

  const submit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (!file) return;
    upload.mutate({ file, kind }, {
      onSuccess: (document) => {
        setFile(null);
        setInputKey((key) => key + 1);
        void queryClient.invalidateQueries({ queryKey: ["companies", companyId, "documents"] });
        if (document.kind === "xml" || document.kind === "excel" || isInvoiceDocumentImport(document) || isInvoiceSpreadsheetImport(document)) onUploaded(document);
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
          <CardDescription>Upload an invoice PDF or image. Scanned pages are read automatically, then you can review and edit the final invoice preview. You can also upload a GST 2A/2B Excel workbook for B2B Purchase drafts or a GSTR-1 CSV for B2B Sales drafts. Credit/debit notes and amended invoices are not imported.</CardDescription>
        ) : kind === "pdf" ? (
          <CardDescription>Store PDFs privately. Invoice PDFs can be previewed and imported; scanned PDFs are read automatically with browser OCR.</CardDescription>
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
              ? "Upload Excel vouchers or invoice PDFs/images; scanned pages are read automatically. Files are deleted after 24 hours."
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
                : kind === "invoice" ? ".pdf,.xlsx,.xls,.csv" : path === "/documents/pdf" ? ".pdf" : ".csv,.xlsx,.xls"}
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
                    const downloadUrl = `/api/v1/companies/${companyId}/documents/${document.id}/download`;
                    const importable = document.kind === "xml" || document.kind === "excel" || isInvoiceDocumentImport(document) || isInvoiceSpreadsheetImport(document);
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
  onDocumentUpdate,
  onClose,
}: {
  companyId: string;
  document: DocumentRecord;
  defaultPdfVoucherType?: "Sales" | "Purchase";
  onDocumentUpdate: (document: DocumentRecord) => void;
  onClose: () => void;
}) {
  const [checkTally, setCheckTally] = useState(false);
  const [sourceCompanyGstin, setSourceCompanyGstin] = useState("");
  const [targetCompanyId, setTargetCompanyId] = useState("");
  const [salesPartyLedger, setSalesPartyLedger] = useState("");
  const [invoiceVoucherType, setInvoiceVoucherType] = useState(defaultPdfVoucherType ?? "");
  const [templateId, setTemplateId] = useState("");
  const [voucherEdits, setVoucherEdits] = useState<Record<number, ImportVoucherEdit>>({});
  const [masterMappings, setMasterMappings] = useState<{
    ledger: Record<string, string>;
    "voucher-type": Record<string, string>;
    "stock-item": Record<string, string>;
    unit: Record<string, string>;
  }>({ ledger: {}, "voucher-type": {}, "stock-item": {}, unit: {} });
  const [previewVoucherEdits, setPreviewVoucherEdits] = useState<ImportVoucherEdit[] | undefined>();
  const [editsPending, setEditsPending] = useState(false);
  const [editingVouchers, setEditingVouchers] = useState<Record<number, boolean>>({});
  const isEditingAnyVoucher = Object.values(editingVouchers).some(Boolean);
  const templates = useImportTemplates(companyId, "invoice");
  const supportsCustomTemplate = /\.(csv|xls|xlsx|pdf|png|jpe?g|webp)$/i.test(document.filename);
  const fileFormat = /\.(pdf|png|jpe?g|webp)$/i.test(document.filename) ? "pdf" : "spreadsheet";
  const matchingTemplates = useMemo(
    () => templates.data?.filter((template) => template.file_format === fileFormat) ?? [],
    [templates.data, fileFormat],
  );
  const selectedTemplate = matchingTemplates.find((template) => template.id === templateId);
  const invoiceDocument = isInvoiceDocumentImport(document);
  const ocrImport = isOcrInvoiceImport(document);
  const canCreateTemplateFromDocument = supportsCustomTemplate && (!ocrImport || document.ocr_ready);
  const canSelectVoucherType = invoiceDocument || supportsCustomTemplate;
  const companies = useCompanies();
  const sourceCompanyTarget = companies.data?.find((company) => company.id === companyId);
  const compatibleCompanies = useMemo(() => (companies.data ?? []).filter((company) =>
    !sourceCompanyTarget || company.connector_id === sourceCompanyTarget.connector_id,
  ), [companies.data, sourceCompanyTarget]);
  const preview = useImportPreview(companyId, document.id, checkTally, {
    targetCompanyId: targetCompanyId || companyId,
    sourceCompanyGstin: sourceCompanyGstin || undefined,
    salesPartyLedger: salesPartyLedger || undefined,
    voucherType: canSelectVoucherType ? invoiceVoucherType || undefined : undefined,
    templateId: templateId || undefined,
    vouchers: previewVoucherEdits,
    ledgerMappings: masterMappings.ledger,
    voucherTypeMappings: masterMappings["voucher-type"],
    stockItemMappings: masterMappings["stock-item"],
    unitMappings: masterMappings.unit,
    enabled: !ocrImport || document.ocr_ready,
  });
  const post = usePostDocumentImport(companyId, document.id);
  const masterCompanyId = targetCompanyId || companyId;
  const targetLedgers = useLedgers(masterCompanyId);
  const ledgerGroups = useLedgerGroups(masterCompanyId);
  const voucherTypes = useQuery({
    queryKey: ["companies", masterCompanyId, "voucher-types"],
    enabled: Boolean(masterCompanyId) && checkTally,
    queryFn: ({ signal }) => apiRequest(
      `/companies/${masterCompanyId}/voucher-types?limit=1000`,
      z.object({ items: z.array(z.object({ name: z.string() })) }),
      { signal },
    ),
  });
  const stockItems = useQuery({
    queryKey: ["companies", masterCompanyId, "stock-items"],
    enabled: Boolean(masterCompanyId) && (isEditingAnyVoucher || checkTally),
    queryFn: ({ signal }) => apiRequest(
      `/companies/${masterCompanyId}/stock-items?limit=1000`,
      z.object({ items: z.array(z.object({ name: z.string(), unit: z.string().optional() })) }),
      { signal },
    ),
  });
  const units = useQuery({
    queryKey: ["companies", masterCompanyId, "units"],
    enabled: Boolean(masterCompanyId) && (isEditingAnyVoucher || checkTally),
    queryFn: ({ signal }) => apiRequest(
      `/companies/${masterCompanyId}/units?limit=1000`,
      z.object({ items: z.array(z.object({ name: z.string(), original_name: z.string().optional() })) }),
      { signal },
    ),
  });
  const [confirmPost, setConfirmPost] = useState(false);
  const [ledgerToCreate, setLedgerToCreate] = useState<
    (Extract<MissingMaster, { kind: "ledger" }> & { voucher?: ImportVoucher; lineIndex?: number }) | null
  >(null);
  const [stockItemToCreate, setStockItemToCreate] = useState<
    (Extract<MissingMaster, { kind: "stock-item" }> & { voucher?: ImportVoucher; inventoryIndex?: number }) | null
  >(null);
  const [unitToCreate, setUnitToCreate] = useState<{ voucher?: ImportVoucher; index?: number; name: string } | null>(null);
  const [masterFeedback, setMasterFeedback] = useState<string | null>(null);
  const data = preview.data;
  const visibleVouchers = data?.vouchers.map((base) => {
    const edit = voucherEdits[base.index];
    const voucher = edit ? { ...base, ...edit, errors: base.errors, total: base.total, posting: base.posting } : base;
    const mapName = (mappings: Record<string, string>, name: string) =>
      Object.entries(mappings).find(([source]) => source.toLowerCase() === name.toLowerCase())?.[1] ?? name;
    return {
      ...voucher,
      voucher_type: mapName(masterMappings["voucher-type"], voucher.voucher_type),
      party: mapName(masterMappings.ledger, voucher.party),
      lines: voucher.lines.map((line) => ({
        ...line,
        ledger: mapName(masterMappings.ledger, line.ledger),
      })),
      inventory: voucher.inventory.map((item) => ({
        ...item,
        stock_item: mapName(masterMappings["stock-item"], item.stock_item),
        unit: mapName(masterMappings.unit, item.unit),
      })),
    };
  });
  const sourceCompanies = data?.source_companies ?? [];
  const selectedSource = sourceCompanies.find((source) => source.gstin === sourceCompanyGstin);
  const selectedTarget = compatibleCompanies.find((company) => company.id === (targetCompanyId || companyId));
  const missingMasters = data?.checked_against_tally ? collectMissingMasters(visibleVouchers ?? []) : [];

  useEffect(() => {
    setVoucherEdits({});
    setMasterMappings({ ledger: {}, "voucher-type": {}, "stock-item": {}, unit: {} });
    setPreviewVoucherEdits(undefined);
    setEditsPending(false);
    setEditingVouchers({});
    setCheckTally(false);
  }, [document.id]);

  function selectTemplate(nextTemplateId: string) {
    setTemplateId(nextTemplateId);
    setVoucherEdits({});
    setMasterMappings({ ledger: {}, "voucher-type": {}, "stock-item": {}, unit: {} });
    setPreviewVoucherEdits(undefined);
    setEditingVouchers({});
    setCheckTally(false);
  }

  function mapMasterToExisting(kind: MissingMaster["kind"], sourceName: string, targetName: string) {
    setMasterMappings((mappings) => {
      const byKind = { ...mappings[kind] };
      if (targetName) byKind[sourceName] = targetName;
      else delete byKind[sourceName];
      return { ...mappings, [kind]: byKind };
    });
    setPreviewVoucherEdits(Object.values(voucherEdits));
    setEditsPending(false);
    setEditingVouchers({});
    setCheckTally(true);
  }

  function updateVoucher(voucher: ImportVoucher, update: (current: ImportVoucherEdit) => ImportVoucherEdit) {
    const current = voucherEdits[voucher.index] ?? voucherEdit(voucher);
    setVoucherEdits((edits) => ({ ...edits, [voucher.index]: update(current) }));
    setEditsPending(true);
    setCheckTally(false);
  }

  function selectVoucherParty(voucher: ImportVoucher, selectedParty: string) {
    const current = voucherEdits[voucher.index] ?? voucherEdit(voucher);
    const updated = applyPartySelection(current, voucher, selectedParty);
    const nextEdits = { ...voucherEdits, [voucher.index]: updated };
    setVoucherEdits(nextEdits);
    if (editingVouchers[voucher.index]) {
      setEditsPending(true);
      setCheckTally(false);
    } else {
      setPreviewVoucherEdits(Object.values(nextEdits));
      setEditsPending(false);
    }
  }

  function selectSellerOrBuyer(voucher: ImportVoucher, role: "seller" | "buyer", selectedName: string) {
    const current = voucherEdits[voucher.index] ?? voucherEdit(voucher);
    const updated = applySellerBuyerSelection(current, voucher, role, selectedName);
    const nextEdits = { ...voucherEdits, [voucher.index]: updated };
    setVoucherEdits(nextEdits);
    if (editingVouchers[voucher.index]) {
      setEditsPending(true);
      setCheckTally(false);
    } else {
      setPreviewVoucherEdits(Object.values(nextEdits));
      setEditsPending(false);
    }
  }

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
      setMasterMappings({ ledger: {}, "voucher-type": {}, "stock-item": {}, unit: {} });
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
          {ocrImport ? <InvoiceOcr companyId={companyId} document={document} onSaved={onDocumentUpdate} /> : null}
          <div className="flex flex-wrap gap-2">
            <Button
              variant="outline"
              onClick={() => setCheckTally(true)}
              disabled={(ocrImport && !document.ocr_ready) || preview.isFetching || (sourceCompanies.length > 0 && !targetCompanyId)}
            >
              {preview.isFetching ? "Checking against Tally…" : checkTally ? "Refresh Tally check" : "Check all ledgers in Tally"}
            </Button>
            <Button variant="ghost" onClick={onClose}>Close preview</Button>
          </div>
          {canSelectVoucherType ? (
            <label className="grid max-w-xl gap-1 text-sm">
              Import this invoice as
              <select
                className="h-9 rounded-md border border-input bg-background px-3"
                value={invoiceVoucherType}
                onChange={(event) => {
                  setInvoiceVoucherType(event.target.value);
                  setVoucherEdits({});
                  setPreviewVoucherEdits(undefined);
                  setEditingVouchers({});
                  setCheckTally(false);
                }}
              >
                <option value="">Determine automatically (from file or company GSTIN)</option>
                <option value="Sales">Sales (the selected company issued this invoice)</option>
                <option value="Purchase">Purchase (the selected company received this invoice)</option>
                <option value="Journal">Journal</option>
                <option value="Payment">Payment</option>
                <option value="Receipt">Receipt</option>
                <option value="Contra">Contra</option>
                <option value="Credit Note">Credit Note</option>
                <option value="Debit Note">Debit Note</option>
              </select>
              <span className="text-xs text-muted-foreground">
                Select the Entry Type manually when using a saved template or when the company GSTIN does not match either party.
              </span>
            </label>
          ) : null}
          {matchingTemplates.length || canCreateTemplateFromDocument ? (
            <div className="flex flex-wrap items-end gap-3">
              {matchingTemplates.length ? (
                <label className="grid min-w-64 flex-1 max-w-xl gap-1 text-sm">
                  Import format
                  <select
                    className="h-9 rounded-md border border-input bg-background px-3"
                    value={templateId}
                    onChange={(event) => selectTemplate(event.target.value)}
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
              {selectedTemplate ? (
                <ImportTemplateEditor
                  key={selectedTemplate.id}
                  companyId={companyId}
                  kind="invoice"
                  documentId={document.id}
                  documentName={document.filename}
                  initialTemplate={selectedTemplate}
                  triggerLabel="Edit / delete format"
                  onUpdated={() => void preview.refetch()}
                  onDeleted={(deletedId) => {
                    if (templateId === deletedId) selectTemplate("");
                  }}
                />
              ) : null}
              {canCreateTemplateFromDocument ? (
                <ImportTemplateEditor
                  companyId={companyId}
                  kind="invoice"
                  documentId={document.id}
                  documentName={document.filename}
                  triggerLabel="Create format with AI"
                  onCreated={(created) => selectTemplate(created.id)}
                  onUpdated={() => void preview.refetch()}
                  onDeleted={(deletedId) => {
                    if (templateId === deletedId) selectTemplate("");
                  }}
                />
              ) : null}
            </div>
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
                    setMasterMappings({ ledger: {}, "voucher-type": {}, "stock-item": {}, unit: {} });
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
            </section>
          ) : null}
          {data?.vouchers.some((voucher) => voucher.requires_party_ledger) ? (
            <section className="grid gap-2 rounded-md border p-3" aria-label="B2C sales party ledger">
              <label className="grid gap-1 text-sm">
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
              {targetLedgers.isError ? (
                <p role="alert" className="text-sm text-destructive">Could not load ledgers from the selected Tally company.</p>
              ) : null}
            </section>
          ) : null}
          {preview.isPending ? <Skeleton className="h-20" /> : null}
          {preview.isError ? (
            <div className="space-y-2">
              <ErrorState error={preview.error} onRetry={() => void preview.refetch()} />
              {canCreateTemplateFromDocument ? (
                <div className="flex flex-wrap items-center justify-between gap-2 rounded-md border bg-muted/20 p-3 text-xs text-muted-foreground">
                  <span>
                    Format not recognized? Use any free AI (ChatGPT, Gemini, Claude) to create a reusable template for this account.
                  </span>
                  <ImportTemplateEditor
                    companyId={companyId}
                    kind="invoice"
                    documentId={document.id}
                    documentName={document.filename}
                    triggerLabel="Generate template with AI"
                    triggerVariant="secondary"
                    onCreated={(created) => selectTemplate(created.id)}
                  />
                </div>
              ) : null}
            </div>
          ) : null}
          {data ? (
            <>
              <p className="text-sm text-muted-foreground">Review the invoice preview. Changes stay here until you click Done editing or Post to Tally.</p>
              <div className="flex flex-wrap gap-2 text-sm">
                <Badge variant="success">{data.valid_count} valid</Badge>
                <Badge variant={data.error_count ? "destructive" : "neutral"}>{data.error_count} with errors</Badge>
                <Badge variant="neutral">{data.posted_count} posted</Badge>
                {data.checked_against_tally ? <Badge variant="primary">Checked against Tally</Badge> : null}
              </div>
              {data.warnings.map((warning) => <p key={warning} className="text-sm text-warning">{warning}</p>)}
              {(isEditingAnyVoucher || checkTally) && (targetLedgers.isError || voucherTypes.isError || stockItems.isError || units.isError) ? (
                <div className="flex flex-wrap items-center justify-between gap-2 rounded-md border border-destructive/30 p-3">
                  <p role="alert" className="text-sm text-destructive">Could not load existing Tally master choices from the selected company.</p>
                  <Button
                    type="button"
                    size="sm"
                    variant="outline"
                    disabled={targetLedgers.isFetching || voucherTypes.isFetching || stockItems.isFetching || units.isFetching}
                    onClick={() => {
                      void targetLedgers.refetch();
                      void voucherTypes.refetch();
                      void stockItems.refetch();
                      void units.refetch();
                    }}
                  >
                    Retry choices
                  </Button>
                </div>
              ) : null}
              {masterFeedback ? <p role="status" className="text-sm text-muted-foreground">{masterFeedback}</p> : null}
              {data.checked_against_tally && !missingMasters.length ? (
                <p role="status" className="text-sm text-success">All required Tally masters were found.</p>
              ) : null}
              {missingMasters.length ? (
                <section className="rounded-md border border-warning/40 bg-warning/5 p-3" aria-label="Resolve missing Tally masters">
                  <h3 className="text-sm font-medium">Resolve missing Tally masters</h3>
                  <p className="mt-1 text-xs text-muted-foreground">Map each missing master to an existing master of the same type, or create it in Tally.</p>
                  <ul className="mt-3 grid gap-2 sm:grid-cols-2">
                    {missingMasters.map((master) => (
                      <li key={`${master.kind}:${master.name}`} className="flex flex-wrap items-center justify-between gap-2 rounded border bg-card p-2 text-sm">
                        <span className="break-all">{master.name}</span>
                        <div className="flex flex-wrap items-center gap-2">
                          {master.kind === "ledger" ? (
                            <select
                              aria-label={`Map missing ledger ${master.name} to an existing ledger`}
                              className="h-9 max-w-56 rounded-md border border-input bg-background px-2 text-sm"
                              value={masterMappings.ledger[master.name] ?? ""}
                              disabled={targetLedgers.isPending || targetLedgers.isError || preview.isFetching}
                              onChange={(event) => {
                                setMasterFeedback(null);
                                mapMasterToExisting(master.kind, master.name, event.target.value);
                              }}
                            >
                              <option value="">Use existing ledger…</option>
                              {(targetLedgers.data?.ledgers ?? []).map((ledger) => (
                                <option key={ledger.id} value={ledger.name}>{ledger.name}</option>
                              ))}
                            </select>
                          ) : master.kind === "voucher-type" ? (
                            <select
                              aria-label={`Map missing voucher type ${master.name} to an existing voucher type`}
                              className="h-9 max-w-56 rounded-md border border-input bg-background px-2 text-sm"
                              value={masterMappings["voucher-type"][master.name] ?? ""}
                              disabled={voucherTypes.isPending || voucherTypes.isError || preview.isFetching}
                              onChange={(event) => {
                                setMasterFeedback(null);
                                mapMasterToExisting(master.kind, master.name, event.target.value);
                              }}
                            >
                              <option value="">Use existing voucher type…</option>
                              {(voucherTypes.data?.items ?? []).map((type) => (
                                <option key={type.name} value={type.name}>{type.name}</option>
                              ))}
                            </select>
                          ) : master.kind === "stock-item" ? (
                            <select
                              aria-label={`Map missing stock item ${master.name} to an existing stock item`}
                              className="h-9 max-w-56 rounded-md border border-input bg-background px-2 text-sm"
                              value={masterMappings["stock-item"][master.name] ?? ""}
                              disabled={stockItems.isPending || stockItems.isError || preview.isFetching}
                              onChange={(event) => {
                                setMasterFeedback(null);
                                mapMasterToExisting(master.kind, master.name, event.target.value);
                              }}
                            >
                              <option value="">Use existing stock item…</option>
                              {(stockItems.data?.items ?? []).map((item) => (
                                <option key={item.name} value={item.name}>
                                  {item.name}{item.unit ? ` · ${item.unit}` : ""}
                                </option>
                              ))}
                            </select>
                          ) : (
                            <select
                              aria-label={`Map missing unit ${master.name} to an existing unit`}
                              className="h-9 max-w-56 rounded-md border border-input bg-background px-2 text-sm"
                              value={masterMappings.unit[master.name] ?? ""}
                              disabled={units.isPending || units.isError || preview.isFetching}
                              onChange={(event) => {
                                setMasterFeedback(null);
                                mapMasterToExisting(master.kind, master.name, event.target.value);
                              }}
                            >
                              <option value="">Use existing unit…</option>
                              {(units.data?.items ?? []).map((unit) => (
                                <option key={unit.name} value={unit.name}>{unit.name}</option>
                              ))}
                            </select>
                          )}
                          {master.kind !== "voucher-type" ? (
                            <Button
                              size="sm"
                              variant="outline"
                              onClick={() => {
                                setMasterFeedback(null);
                                if (master.kind === "ledger") setLedgerToCreate(master);
                                else if (master.kind === "stock-item") setStockItemToCreate(master);
                                else setUnitToCreate({ name: master.name });
                              }}
                            >
                              Create {master.kind === "ledger" ? "ledger" : master.kind === "stock-item" ? "stock item" : "unit"}
                            </Button>
                          ) : null}
                        </div>
                      </li>
                    ))}
                  </ul>
                  {(targetLedgers.isError || voucherTypes.isError || stockItems.isError || units.isError) ? (
                    <p role="alert" className="mt-2 text-xs text-destructive">Some existing master choices could not be loaded, so mapping is unavailable for those types. Retry loading Tally choices.</p>
                  ) : null}
                </section>
              ) : null}
              {visibleVouchers?.length ? (
                <div className="max-h-[28rem] space-y-3 overflow-y-auto">
                  {visibleVouchers.map((voucher) => (
                    <div key={voucher.index} className="rounded-md border p-3">
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <div className="min-w-0 flex-1">
                          <p className="break-words text-sm font-medium">
                            {voucher.voucher_type || "Voucher"} · {voucher.reference || "No invoice number"} · {voucher.date || "Date missing"}
                          </p>
                          <p className="mt-1 break-words text-sm text-muted-foreground">
                            {voucher.party || "Party not detected"}
                            {voucher.narration ? ` · ${voucher.narration}` : ""}
                            {" · Invoice total "}{voucher.invoice_total ?? voucher.total}
                            {" · Voucher debits "}{voucher.total}
                          </p>
                          {voucher.seller_name || voucher.buyer_name ? (
                            <p className="mt-1 break-words text-xs text-muted-foreground">
                              Seller: {voucher.seller_name || "Not detected"}
                              {" · "}
                              Buyer: {voucher.buyer_name || "Not detected"}
                            </p>
                          ) : null}
                          {voucher.gstin || voucher.place_of_supply ? (
                            <p className="mt-1 break-words text-sm text-muted-foreground">
                              {voucher.gstin ? `GSTIN ${voucher.gstin}` : ""}
                              {voucher.gstin && voucher.place_of_supply ? " · " : ""}
                              {voucher.place_of_supply ? `Place of supply ${voucher.place_of_supply}` : ""}
                            </p>
                          ) : null}
                          {invoiceDocument || voucher.seller_name || voucher.buyer_name || ["sales", "purchase"].includes(voucher.voucher_type.toLowerCase()) ? (() => {
                            const roleLabel = counterpartyRoleLabel(voucher.voucher_type);
                            const sellerValue = voucher.seller_name || (roleLabel === "Seller" ? voucher.party : "");
                            const buyerValue = voucher.buyer_name || (roleLabel === "Buyer" ? voucher.party : "");
                            const partyOptions = buildInvoicePartyOptions(
                              voucher,
                              targetLedgers.data?.ledgers,
                              [sellerValue, buyerValue, selectedTarget?.name ?? ""].filter(Boolean),
                            );
                            const isLocked = Boolean(
                              voucher.posting && ["QUEUED", "SENT", "ACCEPTED", "SUCCEEDED", "UNCERTAIN"].includes(voucher.posting.status),
                            );
                            const partyMissingInTally = Boolean(
                              targetLedgers.data &&
                              (!voucher.party || !targetLedgers.data.ledgers.some((ledger) =>
                                ledger.name.toLowerCase() === voucher.party.toLowerCase(),
                              )),
                            );
                            return (
                              <div className="mt-2 space-y-2">
                                <div className="grid gap-2 sm:grid-cols-2">
                                  <label className="grid gap-1 text-xs text-muted-foreground">
                                    <span>
                                      Seller {roleLabel === "Seller" ? "(Tally party ledger)" : "(issuer)"}
                                    </span>
                                    <select
                                      aria-label={`Voucher ${voucher.index} seller`}
                                      className="h-9 w-full rounded-md border border-input bg-background px-3 text-sm text-foreground"
                                      value={sellerValue}
                                      disabled={isLocked || targetLedgers.isError}
                                      onChange={(event) => selectSellerOrBuyer(voucher, "seller", event.target.value)}
                                    >
                                      <option value="">Select seller</option>
                                      {partyOptions.map((option) => (
                                        <option key={option.value} value={option.value}>{option.label}</option>
                                      ))}
                                    </select>
                                  </label>
                                  <label className="grid gap-1 text-xs text-muted-foreground">
                                    <span>
                                      Buyer {roleLabel === "Buyer" ? "(Tally party ledger)" : "(recipient)"}
                                    </span>
                                    <select
                                      aria-label={`Voucher ${voucher.index} buyer`}
                                      className="h-9 w-full rounded-md border border-input bg-background px-3 text-sm text-foreground"
                                      value={buyerValue}
                                      disabled={isLocked || targetLedgers.isError}
                                      onChange={(event) => selectSellerOrBuyer(voucher, "buyer", event.target.value)}
                                    >
                                      <option value="">Select buyer</option>
                                      {partyOptions.map((option) => (
                                        <option key={option.value} value={option.value}>{option.label}</option>
                                      ))}
                                    </select>
                                  </label>
                                </div>
                                {partyMissingInTally ? (
                                  <Button
                                    type="button"
                                    size="sm"
                                    variant="outline"
                                    disabled={isLocked}
                                    onClick={() => setLedgerToCreate({
                                      kind: "ledger",
                                      name: voucher.party,
                                      parentGroup: suggestedLedgerGroup(voucher.party, voucher.voucher_type),
                                      voucher,
                                    })}
                                  >
                                    {voucher.party ? `Create “${voucher.party}” in Tally` : `Create ${roleLabel.toLowerCase()} ledger`}
                                  </Button>
                                ) : null}
                              </div>
                            );
                          })() : null}
                        </div>
                        <div className="flex shrink-0 flex-col items-end gap-2">
                          <Badge variant={voucher.errors.length ? "destructive" : voucher.posting?.status === "SUCCEEDED" ? "success" : "neutral"}>
                            {voucher.posting?.status ?? (voucher.errors.length ? "Needs review" : "Ready")}
                          </Badge>
                          <Button
                            type="button"
                            size="sm"
                            variant="outline"
                            aria-pressed={Boolean(editingVouchers[voucher.index])}
                            onClick={() => {
                              if (editingVouchers[voucher.index] && editsPending) {
                                setPreviewVoucherEdits(Object.values(voucherEdits));
                                setEditsPending(false);
                                setCheckTally(false);
                              }
                              setEditingVouchers((current) => ({
                                ...current,
                                [voucher.index]: !current[voucher.index],
                              }));
                            }}
                          >
                            {editingVouchers[voucher.index] ? "Done editing" : "Edit"}
                          </Button>
                        </div>
                      </div>
                      {editingVouchers[voucher.index] ? (
                        <fieldset
                          className="mt-3 grid gap-3 sm:grid-cols-2"
                          disabled={Boolean(voucher.posting && ["QUEUED", "SENT", "ACCEPTED", "SUCCEEDED", "UNCERTAIN"].includes(voucher.posting.status))}
                        >
                          <label className="grid gap-1 text-xs text-muted-foreground">
                            Voucher type
                            <Input value={voucher.voucher_type} onChange={(event) => updateVoucher(voucher, (current) => ({ ...current, voucher_type: event.target.value }))} />
                          </label>
                          <label className="grid gap-1 text-xs text-muted-foreground">
                            Invoice date
                            <Input type="date" value={voucher.date ?? ""} onChange={(event) => updateVoucher(voucher, (current) => ({ ...current, date: event.target.value || null }))} />
                          </label>
                          <label className="grid gap-1 text-xs text-muted-foreground">
                            Invoice number
                            <Input value={voucher.reference} onChange={(event) => updateVoucher(voucher, (current) => ({ ...current, reference: event.target.value }))} />
                          </label>
                          <label className="grid gap-1 text-xs text-muted-foreground">
                            Party
                            <Input value={voucher.party} onChange={(event) => updateVoucher(voucher, (current) => ({ ...current, party: event.target.value }))} />
                          </label>
                          <label className="grid gap-1 text-xs text-muted-foreground">
                            Narration
                            <Input value={voucher.narration} onChange={(event) => updateVoucher(voucher, (current) => ({ ...current, narration: event.target.value }))} />
                          </label>
                          <label className="grid gap-1 text-xs text-muted-foreground">
                            GSTIN
                            <Input value={voucher.gstin} onChange={(event) => updateVoucher(voucher, (current) => ({ ...current, gstin: event.target.value }))} />
                          </label>
                          <label className="grid gap-1 text-xs text-muted-foreground">
                            Place of supply
                            <Input value={voucher.place_of_supply} onChange={(event) => updateVoucher(voucher, (current) => ({ ...current, place_of_supply: event.target.value }))} />
                          </label>
                          <label className="grid gap-1 text-xs text-muted-foreground">
                            Invoice total
                            <Input
                              type="number"
                              step="0.01"
                              value={voucher.invoice_total ?? ""}
                              onChange={(event) => updateVoucher(voucher, (current) => ({
                                ...current,
                                invoice_total: event.target.value === "" ? null : event.target.value,
                              }))}
                            />
                          </label>
                        </fieldset>
                      ) : null}
                      <div className="mt-3 space-y-1">
                        {editingVouchers[voucher.index] ? <h4 className="text-xs font-medium">Ledger lines</h4> : null}
                        {editingVouchers[voucher.index] ? voucher.lines.map((line, index) => (
                          <div key={`${line.ledger}-${index}`} className="grid gap-2 rounded border p-2 sm:grid-cols-[minmax(0,1fr)_8rem_6rem_auto]">
                            <label className="grid gap-1 text-xs text-muted-foreground">
                              Ledger
                              <div className="space-y-1">
                                <select
                                  aria-label={`Voucher ${voucher.index} ledger ${index + 1}`}
                                  className="h-9 w-full rounded-md border border-input bg-background px-3 text-sm"
                                  value={line.ledger}
                                  disabled={targetLedgers.isPending || targetLedgers.isError ||
                                    Boolean(voucher.posting && ["QUEUED", "SENT", "ACCEPTED", "SUCCEEDED", "UNCERTAIN"].includes(voucher.posting.status))}
                                  onChange={(event) => updateVoucher(voucher, (current) => ({
                                    ...current,
                                    lines: current.lines.map((item, itemIndex) => itemIndex === index ? { ...item, ledger: event.target.value } : item),
                                  }))}
                                >
                                  <option value="">Select a ledger</option>
                                  {targetLedgers.data && line.ledger && !targetLedgers.data.ledgers.some((ledger) =>
                                    ledger.name.toLowerCase() === line.ledger.toLowerCase(),
                                  ) ? <option value={line.ledger}>{line.ledger} (not in Tally)</option> : null}
                                  {!targetLedgers.data && line.ledger ? <option value={line.ledger}>{line.ledger}</option> : null}
                                  {(targetLedgers.data?.ledgers ?? []).map((ledger) => (
                                    <option key={ledger.id} value={ledger.name}>{ledger.name}</option>
                                  ))}
                                </select>
                                {targetLedgers.data && (!line.ledger || !targetLedgers.data.ledgers.some((ledger) =>
                                  ledger.name.toLowerCase() === line.ledger.toLowerCase(),
                                )) ? (
                                  <Button
                                    type="button"
                                    size="sm"
                                    variant="ghost"
                                    className="h-auto px-1 py-0 text-xs"
                                    onClick={() => setLedgerToCreate({
                                      kind: "ledger",
                                      name: line.ledger,
                                      parentGroup: suggestedLedgerGroup(line.ledger, voucher.voucher_type),
                                      voucher,
                                      lineIndex: index,
                                    })}
                                  >
                                    {line.ledger ? `Create “${line.ledger}” in Tally` : "Create ledger in Tally"}
                                  </Button>
                                ) : null}
                              </div>
                            </label>
                            <label className="grid gap-1 text-xs text-muted-foreground">
                              Amount
                              <Input
                                type="number"
                                step="0.01"
                                value={line.amount}
                                disabled={Boolean(voucher.posting && ["QUEUED", "SENT", "ACCEPTED", "SUCCEEDED", "UNCERTAIN"].includes(voucher.posting.status))}
                                onChange={(event) => updateVoucher(voucher, (current) => ({
                                  ...current,
                                  lines: current.lines.map((item, itemIndex) => itemIndex === index ? { ...item, amount: event.target.value } : item),
                                }))}
                              />
                            </label>
                            <label className="grid gap-1 text-xs text-muted-foreground">
                              Side
                              <select
                                className="h-9 rounded-md border border-input bg-background px-2 text-sm"
                                value={line.side}
                                disabled={Boolean(voucher.posting && ["QUEUED", "SENT", "ACCEPTED", "SUCCEEDED", "UNCERTAIN"].includes(voucher.posting.status))}
                                onChange={(event) => updateVoucher(voucher, (current) => ({
                                  ...current,
                                  lines: current.lines.map((item, itemIndex) => itemIndex === index
                                    ? { ...item, side: event.target.value === "Dr" ? "Dr" : "Cr" }
                                    : item),
                                }))}
                              >
                                <option value="Dr">Dr</option>
                                <option value="Cr">Cr</option>
                              </select>
                            </label>
                            <label className="flex items-center gap-2 self-end pb-2 text-xs">
                              <input
                                type="checkbox"
                                checked={line.is_party}
                                disabled={Boolean(voucher.posting && ["QUEUED", "SENT", "ACCEPTED", "SUCCEEDED", "UNCERTAIN"].includes(voucher.posting.status))}
                                onChange={(event) => updateVoucher(voucher, (current) => ({
                                  ...current,
                                  lines: current.lines.map((item, itemIndex) => itemIndex === index ? { ...item, is_party: event.target.checked } : item),
                                }))}
                              />
                              Party
                            </label>
                          </div>
                        )) : voucher.lines.map((line, index) => (
                          <p key={`${line.ledger}-${index}`} className="break-words text-sm">
                            <span className="font-medium">{line.ledger || "—"}: </span>
                            {line.amount} {line.side}{line.is_party ? " · Party ledger" : ""}
                          </p>
                        ))}
                      </div>
                      {voucher.inventory.length ? (
                        <div className="mt-3 space-y-1">
                          {editingVouchers[voucher.index] ? <h4 className="text-xs font-medium">Inventory items</h4> : null}
                          {editingVouchers[voucher.index] ? voucher.inventory.map((item, index) => (
                            <div key={`${item.stock_item}-${index}`} className="grid gap-2 rounded border p-2 sm:grid-cols-3">
                              {([
                                ["Stock item", "stock_item"],
                                ["Quantity", "quantity"],
                                ["Unit", "unit"],
                                ["Rate", "rate"],
                                ["Amount", "amount"],
                                ["HSN/SAC", "hsn_code"],
                                ["GST rate", "gst_rate"],
                                ["Additional description", "additional_description"],
                              ] as const).map(([label, key]) => (
                                <label key={key} className="grid gap-1 text-xs text-muted-foreground">
                                  {label}
                                  {key === "stock_item" ? (
                                    <div className="space-y-1">
                                      <select
                                        aria-label={`Voucher ${voucher.index} item ${index + 1} ${label}`}
                                        className="h-9 w-full rounded-md border border-input bg-background px-3 text-sm"
                                        value={item.stock_item}
                                        disabled={stockItems.isPending || stockItems.isError ||
                                          Boolean(voucher.posting && ["QUEUED", "SENT", "ACCEPTED", "SUCCEEDED", "UNCERTAIN"].includes(voucher.posting.status))}
                                        onChange={(event) => {
                                          const selected = stockItems.data?.items.find((stockItem) => stockItem.name === event.target.value);
                                          const selectedUnit = selected?.unit
                                            ? findTallyUnit(units.data?.items, selected.unit)?.name ?? selected.unit
                                            : undefined;
                                          updateVoucher(voucher, (current) => ({
                                            ...current,
                                            inventory: current.inventory.map((row, rowIndex) => rowIndex === index
                                              ? { ...row, stock_item: event.target.value, unit: selectedUnit ?? row.unit }
                                              : row),
                                          }));
                                        }}
                                      >
                                        <option value="">Select a stock item</option>
                                        {stockItems.data && item.stock_item && !stockItems.data.items.some((stockItem) =>
                                          stockItem.name.toLowerCase() === item.stock_item.toLowerCase(),
                                        ) ? <option value={item.stock_item}>{item.stock_item} (not in Tally)</option> : null}
                                        {!stockItems.data && item.stock_item ? <option value={item.stock_item}>{item.stock_item}</option> : null}
                                        {(stockItems.data?.items ?? []).map((stockItem) => (
                                          <option key={stockItem.name} value={stockItem.name}>{stockItem.name}</option>
                                        ))}
                                      </select>
                                      {stockItems.data && (!item.stock_item || !stockItems.data.items.some((stockItem) =>
                                        stockItem.name.toLowerCase() === item.stock_item.toLowerCase(),
                                      )) ? (
                                        <Button
                                          type="button"
                                          size="sm"
                                          variant="ghost"
                                          className="h-auto px-1 py-0 text-xs"
                                          onClick={() => setStockItemToCreate({
                                            kind: "stock-item",
                                            name: item.stock_item,
                                            unit: item.unit,
                                            productCode: item.hsn_code,
                                            voucher,
                                            inventoryIndex: index,
                                          })}
                                        >
                                          {item.stock_item ? `Create “${item.stock_item}” in Tally` : "Create stock item in Tally"}
                                        </Button>
                                      ) : null}
                                    </div>
                                  ) : key === "unit" ? (
                                    <div className="space-y-1">
                                      <select
                                        aria-label={`Voucher ${voucher.index} item ${index + 1} ${label}`}
                                        className="h-9 w-full rounded-md border border-input bg-background px-3 text-sm"
                                        value={findTallyUnit(units.data?.items, item.unit)?.name ?? item.unit}
                                        disabled={units.isPending || units.isError ||
                                          Boolean(voucher.posting && ["QUEUED", "SENT", "ACCEPTED", "SUCCEEDED", "UNCERTAIN"].includes(voucher.posting.status))}
                                        onChange={(event) => updateVoucher(voucher, (current) => ({
                                          ...current,
                                          inventory: current.inventory.map((row, rowIndex) => rowIndex === index
                                            ? { ...row, unit: event.target.value }
                                            : row),
                                        }))}
                                      >
                                        <option value="">Select a unit</option>
                                        {units.data && item.unit && !findTallyUnit(units.data.items, item.unit)
                                          ? <option value={item.unit}>{item.unit} (not in Tally)</option>
                                          : null}
                                        {(units.data?.items ?? []).map((unit) => (
                                          <option key={unit.name} value={unit.name}>
                                            {unit.original_name && unit.original_name !== unit.name
                                              ? `${unit.name} (${unit.original_name})`
                                              : unit.name}
                                          </option>
                                        ))}
                                      </select>
                                      {units.data && (!item.unit || !findTallyUnit(units.data.items, item.unit)) ? (
                                        <Button
                                          type="button"
                                          size="sm"
                                          variant="ghost"
                                          className="h-auto px-1 py-0 text-xs"
                                          onClick={() => setUnitToCreate({ voucher, index, name: item.unit })}
                                        >
                                          {item.unit ? `Create “${item.unit}” in Tally` : "Create unit in Tally"}
                                        </Button>
                                      ) : null}
                                    </div>
                                  ) : (
                                    <Input
                                      aria-label={`Voucher ${voucher.index} item ${index + 1} ${label}`}
                                      type={["quantity", "rate", "amount", "gst_rate"].includes(key) ? "number" : "text"}
                                      step={key === "quantity" ? "0.0001" : "0.01"}
                                      value={item[key] ?? ""}
                                      disabled={Boolean(voucher.posting && ["QUEUED", "SENT", "ACCEPTED", "SUCCEEDED", "UNCERTAIN"].includes(voucher.posting.status))}
                                      onChange={(event) => updateVoucher(voucher, (current) => ({
                                        ...current,
                                        inventory: current.inventory.map((row, rowIndex) => rowIndex === index
                                          ? { ...row, [key]: event.target.value }
                                          : row),
                                      }))}
                                    />
                                  )}
                                </label>
                              ))}
                              <label className="grid gap-1 text-xs text-muted-foreground">
                                Direction
                                <select
                                  className="h-9 rounded-md border border-input bg-background px-2 text-sm"
                                  value={item.direction}
                                  disabled={Boolean(voucher.posting && ["QUEUED", "SENT", "ACCEPTED", "SUCCEEDED", "UNCERTAIN"].includes(voucher.posting.status))}
                                  onChange={(event) => updateVoucher(voucher, (current) => ({
                                    ...current,
                                    inventory: current.inventory.map((row, rowIndex) => rowIndex === index
                                      ? { ...row, direction: event.target.value === "in" ? "in" : "out" }
                                      : row),
                                  }))}
                                >
                                  <option value="in">In</option>
                                  <option value="out">Out</option>
                                </select>
                              </label>
                            </div>
                          )) : voucher.inventory.map((item, index) => (
                            <p key={`${item.stock_item}-${index}`} className="break-words text-sm">
                              <span className="font-medium">{item.stock_item}: </span>
                              {item.quantity} {item.unit} × {item.rate} · {item.amount}
                              {item.hsn_code ? ` · HSN ${item.hsn_code}` : ""}
                              {item.gst_rate !== null && item.gst_rate !== "" ? ` · GST ${item.gst_rate}%` : ""}
                              {item.additional_description ? ` · ${item.additional_description}` : ""}
                            </p>
                          ))}
                        </div>
                      ) : null}
                      {voucher.errors.map((error) => <p key={error} className="mt-1 text-xs text-destructive">{error}</p>)}
                      {voucher.posting?.error ? <p className="mt-1 text-xs text-destructive">{voucher.posting.error}</p> : null}
                    </div>
                  ))}
                </div>
              ) : <p className="text-sm text-muted-foreground">No vouchers were found in this file.</p>}
              <Button
                onClick={() => {
                  if (editsPending) {
                    setPreviewVoucherEdits(Object.values(voucherEdits));
                    setEditsPending(false);
                    setEditingVouchers({});
                    setCheckTally(true);
                    return;
                  }
                  if (!data.checked_against_tally) {
                    setCheckTally(true);
                    return;
                  }
                  setConfirmPost(true);
                }}
                disabled={(!data.valid_count && !editsPending) || preview.isError || preview.isFetching || post.isPending ||
                  (ocrImport && !document.ocr_ready) ||
                  (sourceCompanies.length > 0 && (!targetCompanyId || !sourceCompanyGstin ||
                    (data.vouchers.some((voucher) => voucher.requires_party_ledger) && !salesPartyLedger)))}
              >
                {post.isPending
                  ? "Posting…"
                  : editsPending
                    ? "Save edits & check Tally"
                    : !data.checked_against_tally
                    ? preview.isFetching ? "Checking against Tally…" : "Check Tally to enable posting"
                    : "Post valid vouchers to Tally"}
              </Button>
              {!data.checked_against_tally ? <p className="text-xs text-muted-foreground">This checks voucher types, ledgers, stock items, and units in Tally. Missing masters appear above with options to map to existing masters or create supported ones.</p> : null}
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
          voucher_type: canSelectVoucherType && invoiceVoucherType ? invoiceVoucherType : undefined,
          template_id: templateId || undefined,
          vouchers: Object.values(voucherEdits),
          ledger_mappings: masterMappings.ledger,
          voucher_type_mappings: masterMappings["voucher-type"],
          stock_item_mappings: masterMappings["stock-item"],
          unit_mappings: masterMappings.unit,
        }, { onSuccess: () => setConfirmPost(false) })}
      />
      {ledgerToCreate ? (
        <LedgerFormDialog
          companyId={targetCompanyId || companyId}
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
          onCreated={(name) => {
            if (!ledgerToCreate.voucher) return;
            if (ledgerToCreate.lineIndex === undefined) {
              const role = counterpartyRoleLabel(ledgerToCreate.voucher.voucher_type);
              if (role === "Seller") {
                selectSellerOrBuyer(ledgerToCreate.voucher, "seller", name);
              } else if (role === "Buyer") {
                selectSellerOrBuyer(ledgerToCreate.voucher, "buyer", name);
              } else {
                selectVoucherParty(ledgerToCreate.voucher, name);
              }
              return;
            }
            updateVoucher(ledgerToCreate.voucher, (current) => ({
              ...current,
              lines: current.lines.map((line, index) =>
                index === ledgerToCreate.lineIndex ? { ...line, ledger: name } : line,
              ),
            }));
          }}
        />
      ) : null}
      {stockItemToCreate ? (
        <CatalogMasterDialog
          companyId={targetCompanyId || companyId}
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
          onCreated={(name) => {
            if (!stockItemToCreate.voucher || stockItemToCreate.inventoryIndex === undefined) return;
            updateVoucher(stockItemToCreate.voucher, (current) => ({
              ...current,
              inventory: current.inventory.map((item, index) =>
                index === stockItemToCreate.inventoryIndex ? { ...item, stock_item: name } : item,
              ),
            }));
          }}
        />
      ) : null}
      {unitToCreate ? (
        <CatalogMasterDialog
          companyId={targetCompanyId || companyId}
          endpoint="units"
          title="Unit"
          master={null}
          open
          initialName={unitToCreate.name}
          onClose={() => setUnitToCreate(null)}
          onResult={(result, what) => {
            setUnitToCreate(null);
            onMasterResult(result, what);
          }}
          onCreated={(name) => {
            const targetVoucher = unitToCreate.voucher;
            const targetIndex = unitToCreate.index;
            if (!targetVoucher || targetIndex === undefined) return;
            updateVoucher(targetVoucher, (current) => ({
              ...current,
              inventory: current.inventory.map((item, index) =>
                index === targetIndex ? { ...item, unit: name } : item,
              ),
            }));
          }}
        />
      ) : null}
    </>
  );
}
