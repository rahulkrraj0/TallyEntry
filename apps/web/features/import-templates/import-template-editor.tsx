"use client";

import { useMemo, useState } from "react";
import { Check, Copy, Pencil, Sparkles, Trash2 } from "lucide-react";

import { Button } from "@/components/ui/button";
import { Dialog } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { useAiSuggestTemplate } from "@/features/ai-assistant/api";
import { describeError } from "@/lib/api/errors";

import {
  buildAiTemplatePrompt,
  parseAiTemplateResponse,
  type ParsedAiTemplate,
  type TemplateField,
} from "./ai-template";
import {
  useDeleteImportTemplate,
  useImportTemplates,
  useInspectDocumentForTemplate,
  useInspectImportTemplate,
  useSaveImportTemplate,
  useUpdateImportTemplate,
  type ImportTemplate,
  type InspectedTemplate,
  type TemplateKind,
} from "./api";

const BANK_FIELDS: TemplateField[] = [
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

const INVOICE_SHEET_FIELDS: TemplateField[] = [
  { key: "date", label: "Voucher date", required: true },
  { key: "number", label: "Invoice / voucher number" },
  { key: "ledger", label: "Ledger name", required: true },
  { key: "debit", label: "Debit amount", required: true },
  { key: "credit", label: "Credit amount", required: true },
  { key: "narration", label: "Narration" },
];

const INVOICE_PDF_FIELDS: TemplateField[] = [
  { key: "date", label: "Date label", required: true },
  { key: "number", label: "Invoice number label" },
  { key: "narration", label: "Description label" },
  { key: "party_name", label: "Party / Vendor name (label, =Name, or @after:Header)" },
  { key: "taxable_amount", label: "Taxable / Gross total label" },
  { key: "cgst_amount", label: "CGST amount label" },
  { key: "sgst_amount", label: "SGST amount label" },
  { key: "igst_amount", label: "IGST amount label" },
  { key: "round_off", label: "Round off label" },
  { key: "invoice_total", label: "Invoice grand total label" },
  { key: "debit_ledger", label: "Debit ledger label (2-line mode)" },
  { key: "debit_amount", label: "Debit amount label (2-line mode)" },
  { key: "credit_ledger", label: "Credit ledger label (2-line mode)" },
  { key: "credit_amount", label: "Credit amount label (2-line mode)" },
];

function formatAiWarnings(parsed: ParsedAiTemplate): string[] {
  const warnings: string[] = [];
  if (parsed.unmatchedColumns.length) {
    warnings.push(
      `Skipped unmatched column(s): ${parsed.unmatchedColumns.map((item) => `${item.field} -> "${item.value}"`).join(", ")}.`,
    );
  }
  if (parsed.duplicateColumns.length) {
    warnings.push(`Skipped duplicate column assignment(s): ${parsed.duplicateColumns.join(", ")}.`);
  }
  if (parsed.unmatchedPdfLabels.length) {
    warnings.push(
      `Verify PDF label(s) not found at the start of any detected line: ${parsed.unmatchedPdfLabels.map((item) => `${item.field} ("${item.value}")`).join(", ")}.`,
    );
  }
  if (parsed.unknownKeys.length) {
    warnings.push(`Ignored unsupported key(s): ${parsed.unknownKeys.join(", ")}.`);
  }
  if (parsed.missingRequired.length) {
    warnings.push(`Still required: ${parsed.missingRequired.join(", ")}.`);
  }
  return warnings;
}

function fieldsForFormat(kind: TemplateKind, fileFormat: "spreadsheet" | "pdf"): TemplateField[] {
  if (kind === "bank_statement") return BANK_FIELDS;
  return fileFormat === "pdf" ? INVOICE_PDF_FIELDS : INVOICE_SHEET_FIELDS;
}

export function ImportTemplateEditor({
  companyId,
  kind,
  fileAccept = ".csv,.xlsx,.pdf",
  documentId,
  documentName,
  initialTemplate,
  triggerLabel = "Create custom format",
  triggerVariant = "outline",
  onCreated,
  onUpdated,
  onDeleted,
}: {
  companyId: string;
  kind: TemplateKind;
  fileAccept?: string;
  documentId?: string;
  documentName?: string;
  initialTemplate?: ImportTemplate;
  triggerLabel?: string;
  triggerVariant?: "outline" | "default" | "secondary";
  onCreated?: (template: ImportTemplate) => void;
  onUpdated?: (template: ImportTemplate) => void;
  onDeleted?: (templateId: string) => void;
}) {
  const [open, setOpen] = useState(false);
  const [tab, setTab] = useState<"create" | "saved">("create");
  const [editingTemplate, setEditingTemplate] = useState<ImportTemplate | null>(null);
  const [confirmDeleteId, setConfirmDeleteId] = useState<string | null>(null);
  const [file, setFile] = useState<File | null>(null);
  const [useFilePicker, setUseFilePicker] = useState(!documentId);
  const [inspected, setInspected] = useState<InspectedTemplate | null>(null);
  const [name, setName] = useState("");
  const [mapping, setMapping] = useState<Record<string, string>>({});
  const [aiOpen, setAiOpen] = useState(Boolean(documentId));
  const [showPrompt, setShowPrompt] = useState(false);
  const [copiedPrompt, setCopiedPrompt] = useState(false);
  const [aiResponse, setAiResponse] = useState("");
  const [aiError, setAiError] = useState<string | null>(null);
  const [aiStatus, setAiStatus] = useState<string | null>(null);
  const [aiWarnings, setAiWarnings] = useState<string[]>([]);

  const templates = useImportTemplates(companyId, kind);
  const inspect = useInspectImportTemplate(companyId);
  const inspectDoc = useInspectDocumentForTemplate(companyId);
  const save = useSaveImportTemplate(companyId, kind);
  const update = useUpdateImportTemplate(companyId, kind);
  const remove = useDeleteImportTemplate(companyId, kind);
  const aiSuggest = useAiSuggestTemplate(companyId);

  const activeFormat: "spreadsheet" | "pdf" =
    editingTemplate?.file_format ?? inspected?.file_format ?? "spreadsheet";
  const fields = fieldsForFormat(kind, activeFormat);
  const isPdf = activeFormat === "pdf";
  const isEditing = Boolean(editingTemplate);

  const aiPrompt = useMemo(
    () => (inspected ? buildAiTemplatePrompt({ kind, inspected, fields }) : ""),
    [kind, inspected, fields],
  );

  function clearAiState() {
    setShowPrompt(false);
    setCopiedPrompt(false);
    setAiResponse("");
    setAiError(null);
    setAiStatus(null);
    setAiWarnings([]);
  }

  function reset() {
    setOpen(false);
    setTab("create");
    setEditingTemplate(null);
    setConfirmDeleteId(null);
    setFile(null);
    setUseFilePicker(!documentId);
    setInspected(null);
    setName("");
    setMapping({});
    setAiOpen(Boolean(documentId));
    clearAiState();
    inspect.reset();
    inspectDoc.reset();
    save.reset();
    update.reset();
    remove.reset();
  }

  function startEditing(template: ImportTemplate) {
    setEditingTemplate(template);
    setTab("create");
    setConfirmDeleteId(null);
    setName(template.name);
    setMapping({ ...template.mapping });
    setInspected(null);
    setUseFilePicker(false);
    clearAiState();
    save.reset();
    update.reset();
    if (documentId) {
      inspectDoc.mutate(documentId, {
        onSuccess: (result) => {
          if (result.file_format === template.file_format) {
            setInspected(result);
          }
        },
      });
    }
  }

  function openEditor() {
    setOpen(true);
    setConfirmDeleteId(null);
    if (initialTemplate) {
      startEditing(initialTemplate);
      return;
    }
    setEditingTemplate(null);
    setTab("create");
    setUseFilePicker(!documentId);
    setAiOpen(Boolean(documentId));
    if (documentId && !inspected && !inspectDoc.isPending) {
      inspectDoc.mutate(documentId, {
        onSuccess: (result) => {
          setInspected(result);
          setMapping({});
        },
      });
    }
  }

  async function handleCopyPrompt() {
    if (!aiPrompt) return;
    setAiError(null);
    try {
      await navigator.clipboard.writeText(aiPrompt);
      setCopiedPrompt(true);
      setTimeout(() => setCopiedPrompt(false), 2500);
    } catch {
      setShowPrompt(true);
      setAiError("Clipboard access was blocked. Copy the prompt directly from the box below.");
    }
  }

  function handleAutoMapWithAi() {
    if (!inspected) return;
    setAiError(null);
    setAiStatus(null);
    setAiWarnings([]);
    aiSuggest.mutate(
      {
        kind,
        file_format: inspected.file_format,
        columns: inspected.columns,
        sample_rows: inspected.sample_rows,
        text_lines: inspected.text_lines,
        document_id: documentId,
      },
      {
        onSuccess: (res) => {
          setMapping((current) => ({ ...current, ...res.mapping }));
          const resolvedName = res.saved_template_name || res.suggested_name;
          if (resolvedName) {
            setName(resolvedName);
          }
          if (res.auto_saved && res.saved_template_id && !editingTemplate) {
            const savedObj: ImportTemplate = {
              id: res.saved_template_id,
              name: resolvedName || "AI Format",
              kind,
              file_format: inspected.file_format,
              mapping: res.mapping,
              created_at: new Date().toISOString(),
            };
            setEditingTemplate(savedObj);
            onCreated?.(savedObj);
          }
          const appliedCount = Object.keys(res.mapping).length;
          const costNote = res.usage.cached
            ? "from cache · 0 credits"
            : res.usage.key_owner_type === "byok"
              ? "your API key · 0 platform credits"
              : `${res.usage.credits_charged} credits used`;
          setAiStatus(
            res.auto_saved && resolvedName
              ? `Auto-saved format "${resolvedName}" (${appliedCount} fields · ${res.usage.model || "AI"} · ${costNote}). Future uploads of this format will cost 0 AI tokens! Edit below and click Save changes if needed.`
              : `Auto-mapped ${appliedCount} field${appliedCount === 1 ? "" : "s"} (${res.usage.model || "AI"} · ${costNote}). Fix any check below and click ${isEditing ? "Save changes" : "Save format"}.`,
          );
          const warnings = [...res.warnings];
          if (!res.dry_run_valid && res.dry_run_errors.length) {
            warnings.push(...res.dry_run_errors.map((err) => `Dry-run check: ${err}`));
          }
          setAiWarnings(warnings);
        },
        onError: (err) => {
          setAiError(describeError(err));
        },
      },
    );
  }

  function handleApplyAiJson() {
    if (!inspected) return;
    setAiError(null);
    setAiStatus(null);
    setAiWarnings([]);
    try {
      const parsed = parseAiTemplateResponse(aiResponse, { inspected, fields });
      setMapping((current) => ({ ...current, ...parsed.mapping }));
      if (!name.trim() && parsed.suggestedName) {
        setName(parsed.suggestedName);
      }
      const appliedCount = Object.keys(parsed.mapping).length;
      setAiStatus(`Applied ${appliedCount} field${appliedCount === 1 ? "" : "s"} from AI JSON. Review the fields below and click ${isEditing ? "Save changes" : "Save format"}.`);
      setAiWarnings(formatAiWarnings(parsed));
    } catch (error) {
      setAiError(error instanceof Error ? error.message : "Could not read the pasted JSON.");
    }
  }

  const savedList = templates.data ?? [];
  const mutating = save.isPending || update.isPending;
  const mutationError = save.error ?? update.error;
  const hasRequiredPdfMode =
    kind !== "invoice" ||
    !isPdf ||
    (Boolean(mapping.party_name?.trim()) && Boolean(mapping.invoice_total?.trim())) ||
    (Boolean(mapping.debit_ledger?.trim()) &&
      Boolean(mapping.debit_amount?.trim()) &&
      Boolean(mapping.credit_ledger?.trim()) &&
      Boolean(mapping.credit_amount?.trim()));
  const canSave =
    Boolean(name.trim()) &&
    !mutating &&
    !fields.some((field) => field.required && !mapping[field.key]?.trim()) &&
    hasRequiredPdfMode;

  return (
    <>
      <Button type="button" variant={triggerVariant} size="sm" onClick={openEditor}>
        {triggerLabel}
      </Button>
      <Dialog
        open={open}
        onClose={reset}
        title={
          editingTemplate
            ? `Edit ${kind === "bank_statement" ? "bank statement" : "invoice"} format`
            : `Create ${kind === "bank_statement" ? "bank statement" : "invoice"} format`
        }
        description={
          editingTemplate
            ? "Update the template name or field mappings, then save your changes."
            : "Inspect a sample, map fields manually or with any free AI (ChatGPT, Gemini, Claude), or manage saved formats."
        }
        className="max-h-[90vh] max-w-2xl overflow-y-auto"
      >
        <div className="space-y-4">
          {!initialTemplate && !editingTemplate ? (
            <div className="flex flex-wrap gap-2 border-b pb-3">
              <Button
                type="button"
                size="sm"
                variant={tab === "create" ? "secondary" : "ghost"}
                onClick={() => setTab("create")}
              >
                Create new
              </Button>
              <Button
                type="button"
                size="sm"
                variant={tab === "saved" ? "secondary" : "ghost"}
                onClick={() => {
                  setTab("saved");
                  setConfirmDeleteId(null);
                  remove.reset();
                }}
              >
                Saved formats ({savedList.length})
              </Button>
            </div>
          ) : null}

          {tab === "saved" && !editingTemplate ? (
            <div className="space-y-3">
              {templates.isPending ? <p className="text-sm text-muted-foreground">Loading saved formats…</p> : null}
              {templates.isError ? <p role="alert" className="text-sm text-destructive">{describeError(templates.error)}</p> : null}
              {!templates.isPending && !savedList.length ? (
                <p className="text-sm text-muted-foreground">
                  No saved formats yet for this company. Switch to Create new to save one.
                </p>
              ) : null}
              {remove.isError ? <p role="alert" className="text-sm text-destructive">{describeError(remove.error)}</p> : null}
              <ul className="space-y-2">
                {savedList.map((template) => (
                  <li key={template.id} className="rounded-md border p-3 text-sm">
                    <div className="flex flex-wrap items-start justify-between gap-2">
                      <div>
                        <p className="font-medium">{template.name}</p>
                        <p className="text-xs text-muted-foreground">
                          {template.file_format === "pdf" ? "PDF text / OCR" : "CSV / Excel"} · {Object.keys(template.mapping).length} mapped fields
                        </p>
                      </div>
                      <div className="flex flex-wrap items-center gap-2">
                        <Button type="button" size="sm" variant="outline" onClick={() => startEditing(template)}>
                          <Pencil className="size-3.5" /> Edit
                        </Button>
                        {confirmDeleteId === template.id ? (
                          <>
                            <Button
                              type="button"
                              size="sm"
                              variant="destructive"
                              disabled={remove.isPending}
                              onClick={() => {
                                remove.mutate(template.id, {
                                  onSuccess: () => {
                                    setConfirmDeleteId(null);
                                    onDeleted?.(template.id);
                                  },
                                });
                              }}
                            >
                              {remove.isPending ? "Deleting…" : "Confirm delete"}
                            </Button>
                            <Button type="button" size="sm" variant="ghost" onClick={() => setConfirmDeleteId(null)}>
                              Cancel
                            </Button>
                          </>
                        ) : (
                          <Button type="button" size="sm" variant="ghost" onClick={() => setConfirmDeleteId(template.id)}>
                            <Trash2 className="size-3.5" /> Delete
                          </Button>
                        )}
                      </div>
                    </div>
                  </li>
                ))}
              </ul>
            </div>
          ) : !inspected && !editingTemplate ? (
            documentId && !useFilePicker ? (
              <div className="space-y-3">
                {inspectDoc.isPending ? (
                  <p className="text-sm text-muted-foreground">
                    Reading {documentName || "uploaded file"}…
                  </p>
                ) : null}
                {inspectDoc.isError ? (
                  <>
                    <p role="alert" className="text-sm text-destructive">{describeError(inspectDoc.error)}</p>
                    <div className="flex flex-wrap gap-2">
                      <Button
                        type="button"
                        size="sm"
                        onClick={() => inspectDoc.mutate(documentId, {
                          onSuccess: (result) => {
                            setInspected(result);
                            setMapping({});
                          },
                        })}
                      >
                        Retry reading file
                      </Button>
                      <Button type="button" size="sm" variant="outline" onClick={() => setUseFilePicker(true)}>
                        Choose another sample file
                      </Button>
                    </div>
                  </>
                ) : null}
              </div>
            ) : (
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
                      clearAiState();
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
                        clearAiState();
                      },
                    });
                  }}
                >
                  {inspect.isPending ? "Reading sample…" : "Read sample"}
                </Button>
                {inspect.isError ? <p role="alert" className="text-sm text-destructive">{describeError(inspect.error)}</p> : null}
                <p className="text-xs text-muted-foreground">
                  Only column names or PDF text labels are used to create the template. The sample itself is not saved.
                  PDF mappings require selectable text; scanned images need OCR first.
                </p>
              </div>
            )
          ) : (
            <>
              <label className="grid gap-1 text-sm">
                Template name
                <Input value={name} maxLength={100} onChange={(event) => setName(event.target.value)} placeholder="e.g. Supplier X invoice or My bank export" />
              </label>

              {inspected ? (
                <section className="rounded-md border bg-muted/20 p-3" aria-label="AI template helper">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex items-center gap-2 text-sm font-medium">
                      <Sparkles className="size-4 text-primary" />
                      <span>AI Auto-map &amp; Helper</span>
                    </div>
                    <div className="flex flex-wrap items-center gap-2">
                      <Button
                        type="button"
                        size="sm"
                        disabled={aiSuggest.isPending}
                        onClick={handleAutoMapWithAi}
                      >
                        <Sparkles className="size-3.5" />
                        {aiSuggest.isPending ? "Auto-mapping…" : "Auto-map with AI"}
                      </Button>
                      <Button
                        type="button"
                        size="sm"
                        variant="ghost"
                        onClick={() => setAiOpen((current) => !current)}
                      >
                        {aiOpen ? "Hide manual prompt" : "Manual AI prompt"}
                      </Button>
                    </div>
                  </div>
                  {!aiOpen && aiError ? (
                    <p role="alert" className="mt-2 text-xs text-destructive">
                      {aiError}{" "}
                      <a href="/settings/ai" className="underline">
                        Manage AI keys &amp; recharge credits
                      </a>
                    </p>
                  ) : null}
                  {!aiOpen && aiStatus ? <p role="status" className="mt-2 text-xs text-success">{aiStatus}</p> : null}
                  {aiOpen ? (
                    <div className="mt-3 space-y-3">
                      <p className="text-xs text-muted-foreground">
                        Click <strong>Auto-map with AI</strong> above to fill automatically, or copy the prompt below into ChatGPT, Gemini, or Claude and paste the JSON reply back here.
                      </p>
                      <div className="flex flex-wrap gap-2">
                        <Button type="button" size="sm" variant="outline" onClick={() => void handleCopyPrompt()}>
                          {copiedPrompt ? <Check className="size-3.5" /> : <Copy className="size-3.5" />}
                          {copiedPrompt ? "Copied AI prompt" : "Copy AI prompt"}
                        </Button>
                        <Button
                          type="button"
                          size="sm"
                          variant="ghost"
                          onClick={() => setShowPrompt((current) => !current)}
                        >
                          {showPrompt ? "Hide prompt text" : "View prompt text"}
                        </Button>
                      </div>
                      {showPrompt ? (
                        <textarea
                          readOnly
                          rows={7}
                          aria-label="Generated AI prompt"
                          value={aiPrompt}
                          className="w-full rounded-md border border-input bg-background p-2 font-mono text-xs"
                        />
                      ) : null}
                      <label className="grid gap-1 text-xs font-medium">
                        Paste AI JSON response
                        <textarea
                          rows={5}
                          value={aiResponse}
                          onChange={(event) => setAiResponse(event.target.value)}
                          placeholder={'{\n  "name": "Supplier invoice",\n  "mapping": { ... }\n}'}
                          className="w-full rounded-md border border-input bg-background p-2 font-mono text-xs font-normal"
                        />
                      </label>
                      <div className="flex flex-wrap items-center gap-2">
                        <Button
                          type="button"
                          size="sm"
                          variant="secondary"
                          disabled={!aiResponse.trim()}
                          onClick={handleApplyAiJson}
                        >
                          Apply AI JSON
                        </Button>
                        {aiResponse.trim() ? (
                          <Button
                            type="button"
                            size="sm"
                            variant="ghost"
                            onClick={() => {
                              setAiResponse("");
                              setAiError(null);
                              setAiStatus(null);
                              setAiWarnings([]);
                            }}
                          >
                            Clear
                          </Button>
                        ) : null}
                      </div>
                      {aiError ? (
                        <p role="alert" className="text-xs text-destructive">
                          {aiError}{" "}
                          <a href="/settings/ai" className="underline">
                            Manage AI keys &amp; recharge credits
                          </a>
                        </p>
                      ) : null}
                      {aiStatus ? <p role="status" className="text-xs text-success">{aiStatus}</p> : null}
                      {aiWarnings.map((warning) => (
                        <p key={warning} className="text-xs text-warning">{warning}</p>
                      ))}
                    </div>
                  ) : null}
                </section>
              ) : null}

              {isPdf && kind === "invoice" && inspected ? (
                <div className="max-h-36 overflow-y-auto rounded border bg-muted/30 p-3 text-xs">
                  <p className="mb-2 font-medium">Detected PDF text (label reference — all pages are imported)</p>
                  {inspected.text_lines.map((line, index) => <p key={`${index}-${line}`}>{line}</p>)}
                </div>
              ) : inspected ? (
                <p className="text-xs text-muted-foreground">
                  Sample columns: {inspected.columns.filter(Boolean).join(" · ") || "No header columns detected"}
                </p>
              ) : null}

              <div className="grid gap-3 md:grid-cols-2">
                {fields.map((field) => (
                  <label key={field.key} className="grid gap-1 text-sm">
                    {field.label}{field.required ? " *" : ""}
                    {isPdf || !inspected ? (
                      <Input
                        value={mapping[field.key] ?? ""}
                        maxLength={160}
                        placeholder={isPdf ? "Exact text immediately before the value" : "Exact column header"}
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
                {editingTemplate ? (
                  <Button
                    type="button"
                    variant="outline"
                    onClick={() => {
                      if (initialTemplate) {
                        reset();
                        return;
                      }
                      setEditingTemplate(null);
                      setTab("saved");
                      setName("");
                      setMapping({});
                      setInspected(null);
                      clearAiState();
                    }}
                  >
                    {initialTemplate ? "Cancel" : "Back to saved formats"}
                  </Button>
                ) : (
                  <Button
                    type="button"
                    variant="outline"
                    onClick={() => {
                      setInspected(null);
                      setMapping({});
                      setUseFilePicker(true);
                      clearAiState();
                    }}
                  >
                    Choose another sample
                  </Button>
                )}
                <Button
                  type="button"
                  disabled={!canSave}
                  onClick={() => {
                    const cleanMapping = Object.fromEntries(
                      Object.entries(mapping).filter(([, value]) => value.trim()).map(([key, value]) => [key, value.trim()]),
                    );
                    if (editingTemplate) {
                      update.mutate(
                        {
                          id: editingTemplate.id,
                          name: name.trim(),
                          mapping: cleanMapping,
                        },
                        {
                          onSuccess: (updated) => {
                            onUpdated?.(updated);
                            if (initialTemplate) {
                              reset();
                            } else {
                              setEditingTemplate(null);
                              setTab("saved");
                              setName("");
                              setMapping({});
                              setInspected(null);
                              clearAiState();
                            }
                          },
                        },
                      );
                      return;
                    }
                    if (!inspected) return;
                    save.mutate({
                      name: name.trim(),
                      kind,
                      file_format: inspected.file_format,
                      mapping: cleanMapping,
                    }, {
                      onSuccess: (created) => {
                        onCreated?.(created);
                        reset();
                      },
                    });
                  }}
                >
                  {mutating ? "Saving…" : editingTemplate ? "Save changes" : "Save format"}
                </Button>
                {editingTemplate ? (
                  confirmDeleteId === editingTemplate.id ? (
                    <>
                      <Button
                        type="button"
                        variant="destructive"
                        disabled={remove.isPending}
                        onClick={() => {
                          const targetId = editingTemplate.id;
                          remove.mutate(targetId, {
                            onSuccess: () => {
                              onDeleted?.(targetId);
                              if (initialTemplate) {
                                reset();
                              } else {
                                setEditingTemplate(null);
                                setConfirmDeleteId(null);
                                setTab("saved");
                                setName("");
                                setMapping({});
                                setInspected(null);
                                clearAiState();
                              }
                            },
                          });
                        }}
                      >
                        {remove.isPending ? "Deleting…" : "Confirm delete"}
                      </Button>
                      <Button type="button" variant="ghost" onClick={() => setConfirmDeleteId(null)}>
                        Cancel
                      </Button>
                    </>
                  ) : (
                    <Button type="button" variant="ghost" onClick={() => setConfirmDeleteId(editingTemplate.id)}>
                      <Trash2 className="size-3.5" /> Delete format
                    </Button>
                  )
                ) : null}
              </div>
              {mutationError || remove.error ? (
                <p role="alert" className="text-sm text-destructive">{describeError(mutationError ?? remove.error)}</p>
              ) : null}
              <p className="text-xs text-muted-foreground">
                PDF labels are literal text before a value, such as “Invoice No:” or “Date:”. For invoices, Entry Type (Sales, Purchase, Journal, etc.) is selected manually during import.
              </p>
            </>
          )}
        </div>
      </Dialog>
    </>
  );
}
