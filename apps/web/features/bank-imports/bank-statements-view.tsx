"use client";

import { FileUp, Trash2 } from "lucide-react";
import Link from "next/link";
import { useEffect, useRef, useState, type FormEvent } from "react";

import { ConfirmDialog } from "@/components/dialogs/confirm-dialog";
import { EmptyState } from "@/components/feedback/empty-state";
import { ErrorState } from "@/components/feedback/error-state";
import { PageHeader } from "@/components/layout/page-header";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import { useActiveCompany } from "@/features/companies/company-selector";
import { useBilling } from "@/features/billing/api";
import { hasUploadAccess } from "@/features/billing/plan-access";
import { useCreateLedger, useLedgerGroups, useLedgers } from "@/features/ledgers/api";
import type { Ledger } from "@/features/ledgers/normalize";
import { describeError } from "@/lib/api/errors";
import { formatAmount } from "@/lib/utils/amount";
import { TemplateDownloadMenu } from "@/features/documents/template-download-menu";
import { ImportTemplateEditor } from "@/features/import-templates/import-template-editor";
import { useImportTemplates } from "@/features/import-templates/api";

import {
  useAutoAssignLedgers,
  useBankImport,
  useBankImports,
  useBulkReview,
  useCreateBankLedger,
  useDeleteImport,
  useDeleteLedgerRule,
  useLedgerRules,
  usePostImport,
  useSaveLedgerRule,
  useSetBankLedger,
  useSupportedBanks,
  useUpdateTransaction,
  useUploadStatement,
} from "./api";
import { approvableIds, autoLedgerAssignments, groupForLedger, groupTransactions, isBankLedgerSaved, isLocked, postableCount, postingLabel, problemsFrom, resolveSuggestedLedger, statementProblems, unavailableServerLedgerSuggestion } from "./logic";
import type { ImportSummary, Transaction } from "./schemas";

const SELECT = "h-9 rounded-md border border-input bg-surface px-3 text-sm";
const CREATE_LEDGER_OPTION = "__create_new_ledger__";

export function BankStatementsView() {
  const { active, isPending } = useActiveCompany();
  const [selected, setSelected] = useState<string | null>(null);
  if (isPending) return <Skeleton className="h-40" />;
  if (!active) {
    return (
      <>
        <PageHeader title="Bank statements" />
        <EmptyState
          title="Choose a company first"
          description="Statements are posted into one Tally company."
          action={
            <Button asChild size="sm">
              <Link href="/companies">Go to companies</Link>
            </Button>
          }
        />
      </>
    );
  }
  return (
    <>
      <PageHeader
        title="Bank statements"
        description={`${active.display_name || active.name}. Upload a statement, check what was read, then post Payment and Receipt vouchers to Tally. Nothing is posted until you approve it.`}
      />
      <div className="space-y-6">
        <UploadCard companyId={active.id} onUploaded={setSelected} />
        <ImportList companyId={active.id} selected={selected} onSelect={setSelected} />
        {selected ? <ImportDetailPanel key={selected} companyId={active.id} importId={selected} onDeleted={() => setSelected(null)} /> : null}
      </div>
    </>
  );
}

function UploadCard({ companyId, onUploaded }: { companyId: string; onUploaded: (id: string) => void }) {
  const billing = useBilling();
  const banks = useSupportedBanks();
  const templates = useImportTemplates(companyId, "bank_statement");
  const upload = useUploadStatement(companyId);
  const fileRef = useRef<HTMLInputElement>(null);
  const [bankKey, setBankKey] = useState("");
  const [password, setPassword] = useState("");
  const [selectedFile, setSelectedFile] = useState<File | null>(null);
  const [templateId, setTemplateId] = useState("");
  const tabularFile = /\.(csv|xlsx)$/i.test(selectedFile?.name ?? "");
  const pdfFile = /\.pdf$/i.test(selectedFile?.name ?? "");
  const selectedTemplate = templates.data?.find((template) => template.id === templateId);
  const expectedFormat = tabularFile ? "spreadsheet" : pdfFile ? "pdf" : null;
  const matchingTemplate = selectedTemplate?.file_format === expectedFormat ? selectedTemplate : undefined;
  const canUpload = hasUploadAccess(billing.data?.status, billing.data?.expires_at);

  return (
    <section className="rounded-lg border bg-card p-4 shadow-card" aria-label="Upload a statement">
      <div className="flex flex-wrap items-end gap-3">
        {templates.data?.length ? (
          <label className="text-sm">
            <span className="mb-1 block text-xs text-muted-foreground">Import format</span>
            <select className={SELECT} value={templateId} onChange={(event) => setTemplateId(event.target.value)}>
              <option value="">Automatic format detection</option>
              {templates.data.map((template) => (
                <option key={template.id} value={template.id}>
                  {template.name} ({template.file_format === "pdf" ? "PDF" : "CSV / Excel"})
                </option>
              ))}
            </select>
          </label>
        ) : null}
        <label className="text-sm">
          <span className="mb-1 block text-xs text-muted-foreground">Statement (PDF, image, CSV, or Excel)</span>
          <input
            ref={fileRef}
            type="file"
            accept=".pdf,.png,.jpg,.jpeg,.tif,.tiff,.bmp,.csv,.xlsx"
            className="block text-sm"
            disabled={!canUpload}
            onChange={(event) => {
              setSelectedFile(event.target.files?.[0] ?? null);
              setBankKey("");
            }}
          />
        </label>
        {!tabularFile && !matchingTemplate && banks.isSuccess ? (
          <label className="text-sm">
            <span className="mb-1 block text-xs text-muted-foreground">Bank</span>
            <select className={SELECT} value={bankKey} onChange={(e) => setBankKey(e.target.value)}>
              <option value="">Detect automatically</option>
              {(banks.data ?? []).map((b) => (
                <option key={b.key} value={b.key}>
                  {b.label}
                </option>
              ))}
            </select>
          </label>
        ) : null}
        {pdfFile ? (
          <label className="text-sm">
            <span className="mb-1 block text-xs text-muted-foreground">PDF password (if any)</span>
            <Input type="password" autoComplete="off" value={password} onChange={(e) => setPassword(e.target.value)} className="w-44" />
          </label>
        ) : null}
        <Button
          disabled={!canUpload || upload.isPending || !selectedFile || (templateId !== "" && !matchingTemplate) || (!tabularFile && !matchingTemplate && (banks.isPending || banks.isError))}
          onClick={() => {
            const file = selectedFile;
            if (!file) return;
            upload.mutate(
              { file, bankKey: tabularFile || matchingTemplate ? undefined : bankKey || undefined, pdfPassword: pdfFile ? password || undefined : undefined, templateId: matchingTemplate?.id },
              {
                onSuccess: (imp) => {
                  setPassword("");
                  setBankKey("");
                  setSelectedFile(null);
                  setTemplateId("");
                  if (fileRef.current) fileRef.current.value = "";
                  onUploaded(imp.id);
                },
              },
            );
          }}
        >
          <FileUp /> {upload.isPending ? "Uploading…" : "Upload"}
        </Button>
        <TemplateDownloadMenu section="bank-statements" />
        <ImportTemplateEditor companyId={companyId} kind="bank_statement" />
      </div>
      <p className="mt-2 text-xs text-muted-foreground">
        CSV and Excel (.xlsx) files can include Date, Description/Narration, and Debit/Credit columns, Amount and Type columns, or
        voucher-export columns (Date, Voucher Type, Voucher No, Ledger, Debit, Credit). Voucher exports are grouped by Voucher No.
        For a different layout, create a custom format and link its fields. PDF table formats can be mapped when the PDF has selectable text.
        The file is deleted from the server as soon as it has been read; only extracted draft rows are kept for review.
      </p>
      {billing.isError ? (
        <p role="alert" className="mt-2 text-sm text-destructive">Could not verify your subscription, so uploads are disabled. {describeError(billing.error)}</p>
      ) : !billing.isPending && !canUpload ? (
        <p role="status" className="mt-2 text-sm text-warning">
          An active free trial or subscription is required to upload files. <Link className="underline" href="/subscription">Go to Billing &amp; Subscription</Link> to renew.
        </p>
      ) : null}
      {banks.isError ? (
        <p role="status" className="mt-2 text-xs text-warning">
          PDF/image extraction is unavailable: {describeError(banks.error)} CSV and Excel uploads can still be used.
        </p>
      ) : null}
      {upload.isError ? <p role="alert" className="mt-2 text-sm text-destructive">{describeError(upload.error)}</p> : null}
    </section>
  );
}

function ImportList({ companyId, selected, onSelect }: { companyId: string; selected: string | null; onSelect: (id: string) => void }) {
  const list = useBankImports(companyId);
  if (list.isPending) return <Skeleton className="h-24" />;
  if (list.isError) return <ErrorState error={list.error} onRetry={() => void list.refetch()} />;
  if (list.data.length === 0) return <EmptyState title="No statements yet" description="Upload your first bank statement above." />;
  return (
    <div className="overflow-x-auto rounded-lg border bg-card shadow-card">
      <table className="w-full min-w-[560px] text-left text-sm">
        <thead className="border-b bg-muted/50 text-xs text-muted-foreground">
          <tr>
            <th scope="col" className="px-4 py-2.5 font-medium">File</th>
            <th scope="col" className="px-4 py-2.5 font-medium">Bank</th>
            <th scope="col" className="px-4 py-2.5 font-medium">Status</th>
            <th scope="col" className="px-4 py-2.5 text-right font-medium">Rows</th>
            <th scope="col" className="px-4 py-2.5 text-right font-medium">Posted</th>
          </tr>
        </thead>
        <tbody className="divide-y">
          {list.data.map((i: ImportSummary) => (
            <tr key={i.id} className={`cursor-pointer hover:bg-muted/30 ${selected === i.id ? "bg-accent/40" : ""}`} onClick={() => onSelect(i.id)}>
              <td className="px-4 py-2.5 font-medium">
                <button type="button" className="text-left underline-offset-2 hover:underline" onClick={() => onSelect(i.id)}>
                  {i.source_filename}
                </button>
              </td>
              <td className="px-4 py-2.5 text-muted-foreground">{i.bank_label ?? "—"}</td>
              <td className="px-4 py-2.5">
                <Badge variant={i.status === "READY" ? "success" : i.status === "FAILED" ? "destructive" : "primary"}>{i.status}</Badge>
              </td>
              <td className="num px-4 py-2.5 text-right">{i.counts.total ?? 0}</td>
              <td className="num px-4 py-2.5 text-right">{i.counts.posted ?? 0}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function ImportDetailPanel({ companyId, importId, onDeleted }: { companyId: string; importId: string; onDeleted: () => void }) {
  const detail = useBankImport(companyId, importId);
  const ledgers = useLedgers(companyId);
  const autoAssign = useAutoAssignLedgers(companyId, importId);
  const createLedger = useCreateLedger(companyId);
  const setBank = useSetBankLedger(companyId, importId);
  const createBankLedger = useCreateBankLedger(companyId, importId);
  const rules = useLedgerRules(companyId);
  const saveRule = useSaveLedgerRule(companyId, importId);
  const deleteRule = useDeleteLedgerRule(companyId);
  const update = useUpdateTransaction(companyId, importId);
  const bulk = useBulkReview(companyId, importId);
  const post = usePostImport(companyId, importId);
  const del = useDeleteImport(companyId);
  const [bankLedger, setBankLedger] = useState<string | null>(null);
  const [bankAccountNumber, setBankAccountNumber] = useState<string | null>(null);
  const [ack, setAck] = useState(false);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [ruleKeyword, setRuleKeyword] = useState("");
  const [ruleLedger, setRuleLedger] = useState("");
  const [ledgerOverrides, setLedgerOverrides] = useState<Record<string, string>>({});
  const autoAssignedIds = useRef(new Set<string>());
  const [autoAssignRetry, setAutoAssignRetry] = useState(0);

  useEffect(() => {
    setLedgerOverrides((current) => {
      const next = { ...current };
      for (const transaction of detail.data?.transactions ?? []) {
        if (next[transaction.id] === transaction.ledger_name) delete next[transaction.id];
      }
      return next;
    });
  }, [detail.data]);

  useEffect(() => {
    autoAssignedIds.current.clear();
    setAutoAssignRetry(0);
    autoAssign.reset();
  }, [autoAssign.reset, importId]);

  useEffect(() => {
    const current = detail.data;
    if (
      !current ||
      current.status !== "READY" ||
      autoAssign.isPending ||
      autoAssign.isError ||
      !current.transactions.length
    ) return;
    const assignments = autoLedgerAssignments(
      current.transactions,
      (ledgers.data?.ledgers ?? []).map((ledger) => ledger.name),
      bankLedger ?? current.bank_ledger_name ?? "",
      ledgers.isError,
    ).filter((assignment) => !autoAssignedIds.current.has(assignment.transaction_id));
    if (!assignments.length) return;
    assignments.forEach((assignment) => autoAssignedIds.current.add(assignment.transaction_id));
    autoAssign.mutate(assignments);
  }, [autoAssign.isError, autoAssign.isPending, autoAssign.mutate, autoAssignRetry, bankLedger, detail.data, ledgers.data, ledgers.isError]);

  if (detail.isPending) return <Skeleton className="h-48" />;
  if (detail.isError) return <ErrorState error={detail.error} onRetry={() => void detail.refetch()} />;
  const d = detail.data;
  const ledgerRecords = ledgers.data?.ledgers ?? [];
  const names = ledgerRecords.map((l) => l.name);
  const bankValue = bankLedger ?? d.bank_ledger_name ?? "";
  const accountNumberValue = bankAccountNumber ?? d.bank_account_number ?? "";
  const accountNumberValid = /^\d{6,20}$/.test(accountNumberValue.trim());
  const proposedBankLedger = `${d.bank_label || d.detected_bank || "Bank"} - A/c ending ${accountNumberValue.slice(-4)}`;
  const savedAccountNumber = accountNumberValue === (d.bank_account_number ?? "");
  const bankLedgerExists = names.some((name) => name.trim().toLocaleLowerCase() === bankValue.trim().toLocaleLowerCase());

  if (d.status === "PROCESSING") return <p className="text-sm text-muted-foreground" role="status">Reading the statement…</p>;
  if (d.status === "FAILED") {
    return (
      <div role="alert" className="rounded-md border border-destructive/25 bg-destructive/10 px-3 py-2 text-sm">
        <p className="font-medium">This statement could not be read.</p>
        <p>{d.error}</p>
        <Button className="mt-2" size="sm" variant="outline" onClick={() => del.mutate(d.id, { onSuccess: onDeleted })}>Remove it</Button>
      </div>
    );
  }

  const bc = d.balance_check;
  const approvable = approvableIds(d);
  const postable = postableCount(d);
  const savedBankLedger = isBankLedgerSaved(bankValue, d.bank_ledger_name) && bankLedgerExists;
  const problems = problemsFrom(post.error);
  const rowProblems = statementProblems(d, problems, post.isError ? describeError(post.error) : undefined);
  const hasUncertain = d.transactions.some((t) => t.posting.status === "UNCERTAIN");
  const transactionGroups = groupTransactions(d.transactions, ledgerOverrides);
  const mutationError = [update.error, bulk.error, setBank.error, createBankLedger.error, del.error, saveRule.error, deleteRule.error].find(Boolean);

  return (
    <section className="space-y-4 rounded-lg border bg-card p-4 shadow-card" aria-label={`Statement ${d.source_filename}`}>
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h2 className="text-base font-semibold">{d.source_filename}</h2>
          <p className="text-xs text-muted-foreground">
            {d.bank_label ?? "Bank not identified"} · opening {formatAmount(d.opening_balance)} · closing {formatAmount(d.closing_balance)}
          </p>
        </div>
        <Button variant="ghost" size="sm" onClick={() => setConfirmDelete(true)}>
          <Trash2 /> Delete
        </Button>
      </div>

      {d.warnings.map((w) => (
        <p key={w} className="text-xs text-warning">{w}</p>
      ))}

      {bc ? (
        <div role="status" className={`rounded-md border px-3 py-2 text-sm ${bc.ok ? "border-success/25 bg-success/10" : "border-warning/30 bg-warning/10"}`}>
          {bc.ok ? (
            <p>The extracted amounts add up: every row matches the statement&apos;s own running balance ({bc.rows_checked} rows checked).</p>
          ) : (
            <>
              <p className="font-medium">
                {bc.verifiable ? `${bc.mismatches.length} row(s) do not add up to the statement's running balance.` : "The amounts cannot be cross-checked."}
              </p>
              {bc.note ? <p>{bc.note}</p> : null}
            </>
          )}
        </div>
      ) : null}

      {rowProblems.length > 0 ? (
        <div role="alert" className="rounded-md border border-destructive/25 bg-destructive/10 px-3 py-2 text-sm">
          <h3 className="font-medium">Statement errors to review ({rowProblems.length})</h3>
          <ul className="mt-1 list-disc space-y-1 pl-5 text-xs">
            {rowProblems.map((problem, index) => (
              <li key={`${problem.seq ?? "statement"}-${problem.category}-${index}`}>
                {problem.seq !== null ? `Row ${problem.seq} · ` : ""}{problem.category}: {problem.message}
              </li>
            ))}
          </ul>
        </div>
      ) : null}
      {autoAssign.isError ? (
        <p role="alert" className="flex flex-wrap items-center gap-2 text-sm text-destructive">
          Could not automatically assign matched ledgers: {describeError(autoAssign.error)}
          <Button
            type="button"
            size="sm"
            variant="outline"
            onClick={() => {
              autoAssignedIds.current.clear();
              autoAssign.reset();
              setAutoAssignRetry((retry) => retry + 1);
            }}
          >
            Retry matching
          </Button>
        </p>
      ) : null}

      <div className="flex flex-wrap items-end gap-2">
        <label className="text-sm">
          <span className="mb-1 block text-xs text-muted-foreground">Bank ledger in Tally</span>
          <select
            className={`${SELECT} w-64`}
            value={bankValue}
            onChange={(event) => {
              const nextLedger = event.target.value;
              setBankLedger(nextLedger);
              if (nextLedger) {
                setBank.mutate(
                  { bankLedgerName: nextLedger },
                  { onSuccess: (updated) => setBankLedger(updated.bank_ledger_name ?? "") },
                );
              }
            }}
            disabled={ledgers.isPending || ledgers.isError || setBank.isPending}
          >
            <option value="">Select an existing bank ledger…</option>
            {bankValue && !bankLedgerExists ? <option value={bankValue}>{bankValue} (not found in Tally)</option> : null}
            {names.map((name) => <option key={name} value={name}>{name}</option>)}
          </select>
        </label>
        <label className="text-sm">
          <span className="mb-1 block text-xs text-muted-foreground">Bank account number (review)</span>
          <Input
            inputMode="numeric"
            autoComplete="off"
            value={accountNumberValue}
            onChange={(e) => setBankAccountNumber(e.target.value.replace(/\D/g, "").slice(0, 20))}
            className="w-56"
            placeholder="Extracted from statement"
          />
        </label>
        <Button
          size="sm"
          variant="outline"
          disabled={
            (!bankValue || bankValue === d.bank_ledger_name) && savedAccountNumber ||
            (Boolean(accountNumberValue) && !accountNumberValid) || setBank.isPending
          }
          onClick={() => setBank.mutate(
            { bankLedgerName: bankValue.trim() || undefined, bankAccountNumber: accountNumberValue.trim() || undefined },
            { onSuccess: (updated) => {
              setBankLedger(updated.bank_ledger_name ?? "");
              setBankAccountNumber(updated.bank_account_number ?? "");
              void ledgers.refetch();
            } },
          )}
        >
          Save details
        </Button>
        <Button
          size="sm"
          variant="outline"
          disabled={
            !accountNumberValid || !savedAccountNumber || createBankLedger.isPending || setBank.isPending ||
            ledgers.isPending || ledgers.isError || createBankLedger.data?.status === "UNCERTAIN" ||
            Boolean(bankValue && bankLedgerExists)
          }
          onClick={() => createBankLedger.mutate(undefined, {
            onSuccess: (result) => {
              void ledgers.refetch();
              if (result.status === "SUCCEEDED") setBankLedger(result.ledger_name);
            },
          })}
        >
          {createBankLedger.isPending ? "Creating…" : "Create bank ledger"}
        </Button>
        <Button size="sm" variant="outline" disabled={approvable.length === 0 || bulk.isPending || autoAssign.isPending} onClick={() => bulk.mutate({ ids: approvable, reviewStatus: "APPROVED" })}>
          Approve {approvable.length} clean row(s)
        </Button>
      </div>
      {ledgers.isError ? (
        <p role="status" className="text-xs text-warning">
          Could not refresh Tally ledgers. Saved narration matches can still be assigned, but reconnect the Tally connector to select a bank ledger, create ledgers, or post vouchers. {describeError(ledgers.error)}
        </p>
      ) : null}
      {!ledgers.isError && !ledgers.isPending ? (
        <p className="text-xs text-muted-foreground">
          Select an existing bank ledger from the list, or create one from the reviewed account number below.
        </p>
      ) : null}
      {d.bank_ledger_name && ledgers.isSuccess && !names.some((name) => name.trim().toLocaleLowerCase() === d.bank_ledger_name?.trim().toLocaleLowerCase()) ? (
        <p role="status" className="text-xs text-warning">
          The file identifies “{d.bank_ledger_name}” as its bank ledger, but that ledger is not in this Tally company.
          Choose an existing ledger or create one from the reviewed account number before posting.
        </p>
      ) : null}
      {!d.bank_ledger_name && accountNumberValue && !savedAccountNumber ? (
        <p className="text-xs text-muted-foreground">Save the reviewed account number before creating a bank ledger. The ledger will be named “{proposedBankLedger}” under Bank Accounts.</p>
      ) : null}
      {createBankLedger.data?.status === "SUCCEEDED" ? (
        <p role="status" className="text-xs text-success">Bank ledger “{createBankLedger.data.ledger_name}” is ready to use.</p>
      ) : createBankLedger.data?.status === "UNCERTAIN" ? (
        <p role="status" className="text-xs text-warning">Tally did not confirm the bank-ledger creation. Check Tally’s ledger list before retrying. Job: {createBankLedger.data.job_id ?? "unknown"}.</p>
      ) : createBankLedger.data?.status === "FAILED" ? (
        <p role="alert" className="text-xs text-destructive">Tally could not create the bank ledger: {createBankLedger.data.error ?? "unknown error"}</p>
      ) : null}

      {mutationError ? <p role="alert" className="text-sm text-destructive">{describeError(mutationError)}{problemsFrom(mutationError)[0] ? `: ${problemsFrom(mutationError)[0]!.message}` : ""}</p> : null}
      <p className="text-xs text-muted-foreground">
        Ledger suggestions use similar narrations from transactions you previously approved. Applying a suggestion does not approve or post the row.
      </p>
      {autoAssign.isPending ? (
        <p role="status" className="text-sm text-muted-foreground">Applying matched ledger assignments before approval…</p>
      ) : null}

      <div className="space-y-3 rounded-md border p-3">
        <div>
          <h3 className="text-sm font-medium">Narration-to-ledger automation</h3>
          <p className="text-xs text-muted-foreground">
            Save a word or phrase and its ledger. Matching unassigned rows in this statement and future uploads will be assigned that ledger, but remain pending for your review.
          </p>
        </div>
        <div className="flex flex-wrap items-end gap-2">
          <label className="text-sm">
            <span className="mb-1 block text-xs text-muted-foreground">Word or phrase in narration</span>
            <Input value={ruleKeyword} onChange={(event) => setRuleKeyword(event.target.value)} className="w-56" placeholder="e.g. electricity" />
          </label>
          <label className="text-sm">
            <span className="mb-1 block text-xs text-muted-foreground">Assign ledger</span>
            <select className={SELECT} value={ruleLedger} onChange={(event) => setRuleLedger(event.target.value)} disabled={ledgers.isPending || ledgers.isError}>
              <option value="">Select a Tally ledger…</option>
              {names.map((name) => <option key={name} value={name}>{name}</option>)}
            </select>
          </label>
          <Button
            size="sm"
            disabled={ruleKeyword.trim().length < 2 || !ruleLedger.trim() || saveRule.isPending}
            onClick={() => saveRule.mutate(
              { keyword: ruleKeyword.trim(), ledgerName: ruleLedger.trim() },
              { onSuccess: () => setRuleKeyword("") },
            )}
          >
            {saveRule.isPending ? "Saving…" : "Save rule & assign matches"}
          </Button>
        </div>
        {rules.isError ? <p role="alert" className="text-xs text-destructive">Could not load saved narration rules: {describeError(rules.error)}</p> : null}
        {rules.data?.length ? (
          <ul className="flex flex-wrap gap-2">
            {rules.data.map((rule) => (
              <li key={rule.id} className="flex items-center gap-1 rounded-full border px-2 py-1 text-xs">
                <span>
                  “{rule.keyword}” → {rule.ledger_name}
                  {rule.ledger_name.trim().toLocaleLowerCase() === "suspense" ? " (ignored: Suspense is a fallback)" : ""}
                </span>
                <Button
                  type="button"
                  size="icon"
                  variant="ghost"
                  className="h-6 w-6"
                  aria-label={`Delete rule for ${rule.keyword}`}
                  disabled={deleteRule.isPending}
                  onClick={() => deleteRule.mutate(rule.id)}
                >
                  <Trash2 />
                </Button>
              </li>
            ))}
          </ul>
        ) : null}
      </div>

      <div className="space-y-2" aria-label="Statement transactions">
        <TransactionGroup
          title="Review & post"
          rows={transactionGroups.review}
          defaultOpen
          ledgers={names}
          ledgerRecords={ledgerRecords}
          ledgersUnavailable={ledgers.isError}
          companyId={companyId}
          bankLedger={bankValue}
          autoAssigning={autoAssign.isPending}
          createLedger={createLedger}
          ledgerOverrides={ledgerOverrides}
          onLedgerChange={(id, ledgerName) => setLedgerOverrides((current) => ({ ...current, [id]: ledgerName }))}
          onPatch={(id, body) => update.mutate({ id, body })}
        />
        <TransactionGroup
          title="Suspense ledger"
          rows={transactionGroups.suspense}
          defaultOpen={transactionGroups.suspense.length > 0}
          ledgers={names}
          ledgerRecords={ledgerRecords}
          ledgersUnavailable={ledgers.isError}
          companyId={companyId}
          bankLedger={bankValue}
          autoAssigning={autoAssign.isPending}
          createLedger={createLedger}
          ledgerOverrides={ledgerOverrides}
          onLedgerChange={(id, ledgerName) => setLedgerOverrides((current) => ({ ...current, [id]: ledgerName }))}
          onPatch={(id, body) => update.mutate({ id, body })}
        />
        <TransactionGroup
          title="Needs changes"
          rows={transactionGroups.needsChanges}
          defaultOpen={transactionGroups.needsChanges.length > 0}
          ledgers={names}
          ledgerRecords={ledgerRecords}
          ledgersUnavailable={ledgers.isError}
          companyId={companyId}
          bankLedger={bankValue}
          autoAssigning={autoAssign.isPending}
          createLedger={createLedger}
          ledgerOverrides={ledgerOverrides}
          onLedgerChange={(id, ledgerName) => setLedgerOverrides((current) => ({ ...current, [id]: ledgerName }))}
          onPatch={(id, body) => update.mutate({ id, body })}
        />
        <TransactionGroup
          title="Failed posting"
          rows={transactionGroups.failed}
          ledgers={names}
          ledgerRecords={ledgerRecords}
          ledgersUnavailable={ledgers.isError}
          companyId={companyId}
          bankLedger={bankValue}
          autoAssigning={autoAssign.isPending}
          createLedger={createLedger}
          ledgerOverrides={ledgerOverrides}
          onLedgerChange={(id, ledgerName) => setLedgerOverrides((current) => ({ ...current, [id]: ledgerName }))}
          onPatch={(id, body) => update.mutate({ id, body })}
        />
        <TransactionGroup
          title="Posted to Tally"
          rows={transactionGroups.posted}
          ledgers={names}
          ledgerRecords={ledgerRecords}
          ledgersUnavailable={ledgers.isError}
          companyId={companyId}
          bankLedger={bankValue}
          autoAssigning={autoAssign.isPending}
          createLedger={createLedger}
          ledgerOverrides={ledgerOverrides}
          onLedgerChange={(id, ledgerName) => setLedgerOverrides((current) => ({ ...current, [id]: ledgerName }))}
          onPatch={(id, body) => update.mutate({ id, body })}
        />
      </div>

      {hasUncertain ? (
        <p role="status" className="rounded-md border border-warning/30 bg-warning/10 px-3 py-2 text-sm">
          Some vouchers were sent but Tally did not confirm in time. They may already be in Tally. The connector checks Tally by itself and this page updates when it knows. Do not post them again.
        </p>
      ) : null}

      <div className="flex flex-wrap items-center gap-4 border-t pt-3">
        {bc && !bc.ok ? (
          <label className="flex items-center gap-2 text-sm">
            <input type="checkbox" checked={ack} onChange={(e) => setAck(e.target.checked)} /> I compared with the original statement and accept the differences
          </label>
        ) : null}
        <Button disabled={postable === 0 || !savedBankLedger || setBank.isPending || post.isPending} onClick={() => post.mutate({ acknowledgeBalanceIssues: ack })}>
          Post {postable} voucher(s) to Tally
        </Button>
        {bankValue && !savedBankLedger ? <p className="w-full text-xs text-muted-foreground">Save the bank ledger before posting.</p> : null}
      </div>

      {post.isSuccess ? (
        <p role="status" className="text-sm text-success">
          {post.data.queued > 0 ? `${post.data.queued} voucher(s) are being posted in statement order.` : "No new vouchers to post."}
          {post.data.skipped_duplicates > 0 ? ` Skipped ${post.data.skipped_duplicates} transaction(s) already posted from another statement.` : ""}
        </p>
      ) : null}

      <ConfirmDialog
        open={confirmDelete}
        onClose={() => setConfirmDelete(false)}
        title="Delete this statement?"
        description="The extracted rows are removed. This is refused if any voucher from it was posted, because it is the audit trail for those vouchers."
        confirmLabel="Delete"
        destructive
        pending={del.isPending}
        error={del.error}
        onConfirm={() => del.mutate(d.id, { onSuccess: onDeleted })}
      />
    </section>
  );
}

function TransactionGroup({
  title,
  rows,
  defaultOpen = false,
  ledgers,
  ledgerRecords,
  ledgersUnavailable,
  companyId,
  bankLedger,
  autoAssigning,
  createLedger,
  ledgerOverrides,
  onLedgerChange,
  onPatch,
}: {
  title: string;
  rows: Transaction[];
  defaultOpen?: boolean;
  ledgers: string[];
  ledgerRecords: Ledger[];
  ledgersUnavailable: boolean;
  companyId: string;
  bankLedger: string;
  autoAssigning: boolean;
  createLedger: ReturnType<typeof useCreateLedger>;
  ledgerOverrides: Record<string, string>;
  onLedgerChange: (id: string, ledgerName: string) => void;
  onPatch: (id: string, body: { ledger_name?: string; review_status?: string }) => void;
}) {
  if (rows.length === 0 && title !== "Review & post") return null;

  return (
    <details className="overflow-hidden rounded-md border" open={defaultOpen}>
      <summary className="flex cursor-pointer list-none items-center justify-between gap-3 bg-muted/30 px-3 py-2.5 text-sm font-medium">
        <span>{title}</span>
        <span className="rounded-full border bg-background px-2 py-0.5 text-xs text-muted-foreground">{rows.length}</span>
      </summary>
      {rows.length ? (
        <div className="overflow-x-auto">
          <table className="w-full min-w-[960px] table-fixed text-left text-sm">
            <colgroup>
              <col style={{ width: "4%" }} />
              <col style={{ width: "9%" }} />
              <col style={{ width: "30%" }} />
              <col style={{ width: "9%" }} />
              <col style={{ width: "8%" }} />
              <col style={{ width: "8%" }} />
              <col style={{ width: "16%" }} />
              <col style={{ width: "9%" }} />
              <col style={{ width: "7%" }} />
            </colgroup>
            <thead className="border-b bg-muted/50 text-xs text-muted-foreground">
              <tr>
                <th scope="col" className="px-3 py-2 font-medium">#</th>
                <th scope="col" className="px-3 py-2 font-medium">Date</th>
                <th scope="col" className="px-3 py-2 font-medium">Narration</th>
                <th scope="col" className="px-3 py-2 font-medium">Voucher type</th>
                <th scope="col" className="px-3 py-2 text-right font-medium">Out</th>
                <th scope="col" className="px-3 py-2 text-right font-medium">In</th>
                <th scope="col" className="px-3 py-2 font-medium">Ledger</th>
                <th scope="col" className="px-3 py-2 font-medium">Review</th>
                <th scope="col" className="px-3 py-2 font-medium">Tally</th>
              </tr>
            </thead>
            <tbody className="divide-y">
              {rows.map((t) => (
                <Row
                  key={t.id}
                  t={t}
                  ledgers={ledgers}
                  ledgerRecords={ledgerRecords}
                  ledgersUnavailable={ledgersUnavailable}
                  companyId={companyId}
                  bankLedger={bankLedger}
                  autoAssigning={autoAssigning}
                  ledger={ledgerOverrides[t.id] ?? t.ledger_name}
                  onLedgerChange={(ledgerName) => onLedgerChange(t.id, ledgerName)}
                  createLedger={createLedger}
                  onPatch={(body) => onPatch(t.id, body)}
                />
              ))}
            </tbody>
          </table>
        </div>
      ) : (
        <p className="px-3 py-4 text-sm text-muted-foreground">No transactions are waiting for review.</p>
      )}
    </details>
  );
}

function Row({ t, ledgers, ledgerRecords, ledgersUnavailable, companyId, bankLedger, autoAssigning, ledger, onLedgerChange, createLedger, onPatch }: {
  t: Transaction;
  ledgers: string[];
  ledgerRecords: Ledger[];
  ledgersUnavailable: boolean;
  companyId: string;
  bankLedger: string;
  autoAssigning: boolean;
  ledger: string;
  onLedgerChange: (ledgerName: string) => void;
  createLedger: ReturnType<typeof useCreateLedger>;
  onPatch: (body: { ledger_name?: string; review_status?: string }) => void;
}) {
  const [creatingLedger, setCreatingLedger] = useState(false);
  const ledgerGroups = useLedgerGroups(creatingLedger ? companyId : null);
  const locked = isLocked(t);
  const label = postingLabel(t.posting.status);
  const suggestedLedger = resolveSuggestedLedger(
    t.narration,
    ledgers,
    bankLedger,
    t.suggested_ledger_name,
    ledgersUnavailable,
    Boolean(t.rule_conflict),
  );
  const unavailableSuggestion = unavailableServerLedgerSuggestion(
    t.suggested_ledger_name,
    ledgers,
    bankLedger,
    Boolean(t.rule_conflict),
  );
  const replacementLedger = suggestedLedger;
  const selectedLedgerGroup = groupForLedger(ledgerRecords, ledger);
  const lastBankLedgerReplacement = useRef<string | null>(null);
  const [newLedgerName, setNewLedgerName] = useState("");
  const [newLedgerGroup, setNewLedgerGroup] = useState("");
  const [createLedgerNotice, setCreateLedgerNotice] = useState<string | null>(null);

  useEffect(() => {
    if (
      locked ||
      t.review_status === "SKIPPED" ||
      !bankLedger.trim() ||
      ledger.trim().toLocaleLowerCase() !== bankLedger.trim().toLocaleLowerCase() ||
      !replacementLedger
    ) return;
    const replacementKey = `${bankLedger.trim().toLocaleLowerCase()}=>${replacementLedger.trim().toLocaleLowerCase()}`;
    if (lastBankLedgerReplacement.current === replacementKey) return;
    lastBankLedgerReplacement.current = replacementKey;
    onLedgerChange(replacementLedger);
    onPatch({ ledger_name: replacementLedger });
  }, [bankLedger, ledger, locked, onLedgerChange, onPatch, replacementLedger, t.review_status]);

  function submitNewLedger(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const name = newLedgerName.trim();
    const parentGroup = newLedgerGroup.trim();
    if (!name || !parentGroup || name.toLocaleLowerCase() === bankLedger.trim().toLocaleLowerCase()) return;

    setCreateLedgerNotice(null);
    createLedger.mutate(
      { name, parent_group: parentGroup, opening_balance: "0" },
      {
        onSuccess: (result) => {
          if (result.status === "SUCCEEDED") {
            onLedgerChange(name);
            setCreatingLedger(false);
            setNewLedgerName("");
            onPatch({ ledger_name: name });
            return;
          }
          setCreateLedgerNotice(
            result.status === "UNCERTAIN"
              ? `Tally did not confirm whether “${name}” was created. Check the ledger list before retrying. Job: ${result.job_id}.`
              : result.error ?? `Tally could not create “${name}”.`,
          );
        },
      },
    );
  }

  return (
    <tr className={t.issues.length ? "bg-destructive/5" : undefined}>
      <td className="num px-3 py-2 text-muted-foreground">{t.seq}</td>
      <td className="px-3 py-2">{t.date ?? <span className="text-destructive">{t.raw_date ?? "missing"}</span>}</td>
      <td className="whitespace-normal break-words px-3 py-2 [overflow-wrap:anywhere]">
        <span>{t.narration}</span>
      </td>
      <td className="px-3 py-2">{t.voucher_type ?? "—"}</td>
      <td className="num px-3 py-2 text-right">{t.debit === "0.00" ? "" : formatAmount(t.debit)}</td>
      <td className="num px-3 py-2 text-right">{t.credit === "0.00" ? "" : formatAmount(t.credit)}</td>
      <td className="px-3 py-2">
        <div className="space-y-1">
          <select
            aria-label={`Ledger for row ${t.seq}`}
            className={`${SELECT} w-full min-w-0`}
            value={creatingLedger ? CREATE_LEDGER_OPTION : ledger}
            disabled={locked}
            onChange={(event) => {
              const nextLedger = event.target.value;
              if (nextLedger === CREATE_LEDGER_OPTION) {
                createLedger.reset();
                setCreateLedgerNotice(null);
                setNewLedgerGroup((current) => current || ledgerGroups.data?.groups[0] || "");
                setCreatingLedger(true);
                return;
              }
              const isBankLedger = nextLedger.trim().toLocaleLowerCase() === bankLedger.trim().toLocaleLowerCase();
              const counterLedger = isBankLedger && suggestedLedger ? suggestedLedger : nextLedger;
              if (isBankLedger && !suggestedLedger) return;
              setCreatingLedger(false);
              onLedgerChange(counterLedger);
              if (counterLedger && counterLedger !== t.ledger_name) onPatch({ ledger_name: counterLedger });
            }}
          >
            {ledger && !ledgers.some((name) => name.toLocaleLowerCase() === ledger.toLocaleLowerCase()) ? (
              <option value={ledger}>{ledger} (not found in Tally)</option>
            ) : null}
            {creatingLedger ? <option value={CREATE_LEDGER_OPTION}>+ Create new ledger…</option> : null}
            {ledgers.map((name) => (
              <option
                key={name}
                value={name}
                disabled={name.trim().toLocaleLowerCase() === bankLedger.trim().toLocaleLowerCase()}
              >
                {name}
              </option>
            ))}
            {!creatingLedger ? <option value={CREATE_LEDGER_OPTION}>+ Create new ledger…</option> : null}
          </select>
          {selectedLedgerGroup ? (
            <p className="text-xs text-muted-foreground" aria-live="polite">Group: {selectedLedgerGroup}</p>
          ) : null}
          {suggestedLedger && suggestedLedger !== ledger ? (
            <Button
              type="button"
              size="sm"
              variant="ghost"
              className="h-auto max-w-56 justify-start whitespace-normal px-1 py-0.5 text-left text-xs text-primary"
              disabled={locked}
              onClick={() => {
                setCreatingLedger(false);
                onLedgerChange(suggestedLedger);
                onPatch({ ledger_name: suggestedLedger });
              }}
            >
              Use suggestion: {suggestedLedger} ({t.suggestion_match_count ?? 0} similar)
            </Button>
          ) : null}
          {unavailableSuggestion && unavailableSuggestion !== ledger ? (
            <p className="text-xs text-warning">
              Suggested from a similar transaction: {unavailableSuggestion}. This ledger is not in the selected Tally company.
            </p>
          ) : null}
          {ledger.trim().toLocaleLowerCase() === "suspense" && !suggestedLedger && !unavailableSuggestion && !t.rule_conflict ? (
            <p className="text-xs text-muted-foreground">
              No ledger suggestion found for this narration. Choose a ledger manually or add a narration rule above.
            </p>
          ) : null}
          {t.rule_conflict ? (
            <span className="block text-xs text-warning">Conflicting narration rules match. Choose the ledger manually.</span>
          ) : null}
          {creatingLedger ? (
            <form className="space-y-2 rounded-md border p-2" onSubmit={submitNewLedger}>
              <Input
                aria-label={`New ledger name for row ${t.seq}`}
                autoFocus
                maxLength={255}
                value={newLedgerName}
                onChange={(event) => setNewLedgerName(event.target.value)}
                placeholder="Ledger name"
              />
              <select
                aria-label={`New ledger group for row ${t.seq}`}
                className={`${SELECT} w-full`}
                value={newLedgerGroup}
                onChange={(event) => setNewLedgerGroup(event.target.value)}
                disabled={createLedger.isPending || ledgerGroups.isPending || ledgerGroups.isError || (ledgerGroups.data?.groups.length ?? 0) === 0}
              >
                <option value="">Select a Tally group…</option>
                {(ledgerGroups.data?.groups ?? []).map((group) => <option key={group} value={group}>{group}</option>)}
              </select>
              {ledgerGroups.isError ? <p role="alert" className="text-xs text-destructive">Could not load Tally groups for ledger creation: {describeError(ledgerGroups.error)}</p> : null}
              {createLedger.error ? <p role="alert" className="text-xs text-destructive">{describeError(createLedger.error)}</p> : null}
              {ledgerGroups.isPending ? (
                <p role="status" className="text-xs text-muted-foreground">Loading Tally groups…</p>
              ) : null}
              {!ledgerGroups.isPending && !ledgerGroups.isError && (ledgerGroups.data?.groups.length ?? 0) === 0 ? (
                <p role="status" className="text-xs text-warning">No Tally groups are available. Refresh the company data and try again.</p>
              ) : null}
              {createLedgerNotice ? <p role="status" className="text-xs text-warning">{createLedgerNotice}</p> : null}
              <div className="flex gap-2">
                <Button type="submit" size="sm" disabled={
                  createLedger.isPending ||
                  ledgerGroups.isPending ||
                  ledgerGroups.isError ||
                  !newLedgerName.trim() ||
                  !newLedgerGroup ||
                  newLedgerName.trim().toLocaleLowerCase() === bankLedger.trim().toLocaleLowerCase()
                }>
                  {createLedger.isPending ? "Creating…" : "Create & assign"}
                </Button>
                <Button type="button" size="sm" variant="outline" disabled={createLedger.isPending} onClick={() => {
                  setCreatingLedger(false);
                }}>
                  Cancel
                </Button>
              </div>
              <p className="text-xs text-muted-foreground">The ledger is created in Tally with a zero opening balance and assigned to this row after Tally confirms.</p>
            </form>
          ) : null}
        </div>
      </td>
      <td className="px-3 py-2">
        <div className="flex flex-col gap-1">
          <Button size="sm" variant={t.review_status === "APPROVED" ? "default" : "outline"} disabled={locked || autoAssigning} onClick={() => onPatch({ review_status: t.review_status === "APPROVED" ? "PENDING" : "APPROVED" })}>
            {t.review_status === "APPROVED" ? "Approved" : "Approve"}
          </Button>
          <Button size="sm" variant="ghost" disabled={locked} onClick={() => onPatch({ review_status: t.review_status === "SKIPPED" ? "PENDING" : "SKIPPED" })}>
            {t.review_status === "SKIPPED" ? "Skipped" : "Skip"}
          </Button>
        </div>
      </td>
      <td className="px-3 py-2">
        <Badge variant={label.tone}>{label.text}</Badge>
      </td>
    </tr>
  );
}
