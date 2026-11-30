"use client";

import { useState } from "react";

import { Button } from "@/components/ui/button";
import { Dialog } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { describeError } from "@/lib/api/errors";

import {
  useInspectImportTemplate,
  useSaveImportTemplate,
  type InspectedTemplate,
  type TemplateKind,
} from "./api";

type Field = { key: string; label: string; required?: boolean };

const BANK_FIELDS: Field[] = [
  { key: "date", label: "Transaction date", required: true },
  { key: "narration", label: "Description / narration", required: true },
  { key: "debit", label: "Debit" },
  { key: "credit", label: "Credit" },
  { key: "amount", label: "Amount" },
  { key: "type", label: "Transaction type (Dr/Cr)" },
  { key: "balance", label: "Running balance" },
  { key: "reference", label: "Reference / cheque number" },
  { key: "opening_balance", label: "Opening balance" },
  { key: "account_number", label: "Bank account number" },
  { key: "voucher_number", label: "Voucher number" },
  { key: "voucher_type", label: "Voucher type" },
  { key: "ledger", label: "Ledger name" },
];

const INVOICE_SHEET_FIELDS: Field[] = [
  { key: "date", label: "Voucher date", required: true },
  { key: "type", label: "Voucher type", required: true },
  { key: "number", label: "Invoice / voucher number" },
  { key: "ledger", label: "Ledger name", required: true },
  { key: "debit", label: "Debit amount", required: true },
  { key: "credit", label: "Credit amount", required: true },
  { key: "narration", label: "Narration" },
];

const INVOICE_PDF_FIELDS: Field[] = [
  { key: "date", label: "Date label", required: true },
  { key: "type", label: "Voucher type label (Sales/Purchase)", required: true },
  { key: "number", label: "Invoice number label" },
  { key: "narration", label: "Description label" },
  { key: "debit_ledger", label: "Debit ledger label", required: true },
  { key: "debit_amount", label: "Debit amount label", required: true },
  { key: "credit_ledger", label: "Credit ledger label", required: true },
  { key: "credit_amount", label: "Credit amount label", required: true },
];

export function ImportTemplateEditor({
  companyId,
  kind,
  fileAccept = ".csv,.xlsx,.pdf",
}: {
  companyId: string;
  kind: TemplateKind;
  fileAccept?: string;
}) {
  const [open, setOpen] = useState(false);
  const [file, setFile] = useState<File | null>(null);
  const [inspected, setInspected] = useState<InspectedTemplate | null>(null);
  const [name, setName] = useState("");
  const [mapping, setMapping] = useState<Record<string, string>>({});
  const inspect = useInspectImportTemplate(companyId);
  const save = useSaveImportTemplate(companyId, kind);
  const fields = kind === "bank_statement"
    ? BANK_FIELDS
    : inspected?.file_format === "pdf" ? INVOICE_PDF_FIELDS : INVOICE_SHEET_FIELDS;
  const isPdf = inspected?.file_format === "pdf";

  function reset() {
    setOpen(false);
    setFile(null);
    setInspected(null);
    setName("");
    setMapping({});
    inspect.reset();
    save.reset();
  }

  return (
    <>
      <Button type="button" variant="outline" size="sm" onClick={() => setOpen(true)}>
        Create custom format
      </Button>
      <Dialog
        open={open}
        onClose={reset}
        title={`Create ${kind === "bank_statement" ? "bank statement" : "invoice"} format`}
        description="Upload a sample, link its columns or PDF text labels to TallyEntry fields, then save the mapping for reuse."
        className="max-h-[90vh] max-w-2xl overflow-y-auto"
      >
        <div className="space-y-4">
          {!inspected ? (
            <div className="space-y-3">
              <label className="grid gap-1 text-sm">
                Sample file (CSV, XLSX, or text-based PDF)
                <Input
                  type="file"
                  accept={fileAccept}
                  onChange={(event) => {
                    setFile(event.target.files?.[0] ?? null);
                    setInspected(null);
                    setMapping({});
                  }}
                />
              </label>
              <Button
                type="button"
                disabled={!file || inspect.isPending}
                onClick={() => {
                  if (!file) return;
                  inspect.mutate({ file, kind }, {
                    onSuccess: (result) => {
                      setInspected(result);
                      setMapping({});
                    },
                  });
                }}
              >
                {inspect.isPending ? "Reading sample…" : "Read sample"}
              </Button>
              {inspect.isError ? <p role="alert" className="text-sm text-destructive">{describeError(inspect.error)}</p> : null}
              <p className="text-xs text-muted-foreground">
                Only column names or PDF text labels are used to create the template. The sample itself is not saved.
                PDF mappings require selectable text; scanned images need OCR.
              </p>
            </div>
          ) : (
            <>
              <label className="grid gap-1 text-sm">
                Template name
                <Input value={name} maxLength={100} onChange={(event) => setName(event.target.value)} placeholder="e.g. My bank export" />
              </label>
              {isPdf && kind === "invoice" ? (
                <div className="max-h-36 overflow-y-auto rounded border bg-muted/30 p-3 text-xs">
                  <p className="mb-2 font-medium">Detected PDF text (reference)</p>
                  {inspected.text_lines.map((line, index) => <p key={`${index}-${line}`}>{line}</p>)}
                </div>
              ) : (
                <p className="text-xs text-muted-foreground">
                  Sample columns: {inspected.columns.filter(Boolean).join(" · ") || "No header columns detected"}
                </p>
              )}
              <div className="grid gap-3 md:grid-cols-2">
                {fields.map((field) => (
                  <label key={field.key} className="grid gap-1 text-sm">
                    {field.label}{field.required ? " *" : ""}
                    {isPdf ? (
                      <Input
                        value={mapping[field.key] ?? ""}
                        maxLength={160}
                        placeholder="Exact text immediately before the value"
                        onChange={(event) => setMapping((current) => ({ ...current, [field.key]: event.target.value }))}
                      />
                    ) : (
                      <select
                        className="h-9 rounded-md border border-input bg-background px-3"
                        value={mapping[field.key] ?? ""}
                        onChange={(event) => setMapping((current) => ({ ...current, [field.key]: event.target.value }))}
                      >
                        <option value="">Not mapped</option>
                        {inspected.columns.map((column, index) => (
                          <option key={`${index}-${column}`} value={column}>{column || `Column ${index + 1}`}</option>
                        ))}
                      </select>
                    )}
                  </label>
                ))}
              </div>
              <div className="flex flex-wrap gap-2">
                <Button type="button" variant="outline" onClick={() => { setInspected(null); setMapping({}); }}>
                  Choose another sample
                </Button>
                <Button
                  type="button"
                  disabled={!name.trim() || save.isPending || fields.some((field) => field.required && !mapping[field.key]?.trim())}
                  onClick={() => {
                    const cleanMapping = Object.fromEntries(
                      Object.entries(mapping).filter(([, value]) => value.trim()).map(([key, value]) => [key, value.trim()]),
                    );
                    save.mutate({
                      name: name.trim(),
                      kind,
                      file_format: inspected.file_format,
                      mapping: cleanMapping,
                    }, { onSuccess: reset });
                  }}
                >
                  {save.isPending ? "Saving…" : "Save format"}
                </Button>
              </div>
              {save.isError ? <p role="alert" className="text-sm text-destructive">{describeError(save.error)}</p> : null}
              <p className="text-xs text-muted-foreground">
                PDF labels are literal text before a value, such as “Invoice No:” or “Date:”. Every imported voucher remains a draft and must balance and pass review before posting.
              </p>
            </>
          )}
        </div>
      </Dialog>
    </>
  );
}
