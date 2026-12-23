"use client";

import { Pencil, Plus, Trash2 } from "lucide-react";
import { useQuery } from "@tanstack/react-query";
import Link from "next/link";
import { useCallback, useEffect, useRef, useState, type FormEvent } from "react";
import { z } from "zod";

import { Button } from "@/components/ui/button";
import { ConfirmDialog } from "@/components/dialogs/confirm-dialog";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { DEFAULT_PAGE_SIZE, Pagination, paginateRows } from "@/components/ui/pagination";
import { Skeleton } from "@/components/ui/skeleton";
import { apiRequest } from "@/lib/api/client";
import { useActiveCompany } from "@/features/companies/company-selector";
import { jobSchema, type MutationResult } from "@/lib/api/schemas";
import { VoucherFormDialog } from "@/features/vouchers/voucher-form-dialog";
import { VoucherDetailDialog } from "@/features/vouchers/voucher-detail-dialog";
import { shouldRetryQuery } from "@/lib/api/retry";
import { CatalogMasterDialog } from "./catalog-master-dialog";
import { useDeleteCatalogMaster } from "./catalog-api";
import { VoucherImportSection } from "@/features/documents/document-center-view";

interface DataViewConfig {
  endpoint: string;
  rowPaths: string[];
  dates?: "period" | "as_on";
  search?: { key: string; label: string };
  paginate?: boolean;
  catalogCrud?: boolean;
}

const DATA_VIEWS: Record<string, DataViewConfig> = {
  "/masters/groups": { endpoint: "groups", rowPaths: ["items"], search: { key: "search", label: "Search" }, paginate: true, catalogCrud: true },
  "/masters/stock-groups": { endpoint: "stock-groups", rowPaths: ["items"], search: { key: "search", label: "Search" }, paginate: true, catalogCrud: true },
  "/masters/stock-items": { endpoint: "stock-items", rowPaths: ["items"], search: { key: "search", label: "Search" }, paginate: true, catalogCrud: true },
  "/masters/units": { endpoint: "units", rowPaths: ["items"], search: { key: "search", label: "Search" }, paginate: true, catalogCrud: true },
  "/masters/godowns": { endpoint: "godowns", rowPaths: ["items"], search: { key: "search", label: "Search" }, paginate: true, catalogCrud: true },
  "/masters/cost-centres": { endpoint: "cost-centres", rowPaths: ["items"], search: { key: "search", label: "Search" }, paginate: true, catalogCrud: true },
  "/masters/cost-categories": { endpoint: "cost-categories", rowPaths: ["items"], search: { key: "search", label: "Search" }, paginate: true, catalogCrud: true },
  "/masters/voucher-types": { endpoint: "voucher-types", rowPaths: ["items"], search: { key: "search", label: "Search" }, paginate: true },
  "/sales": { endpoint: "sales", rowPaths: ["items"], dates: "period", search: { key: "search", label: "Search" }, paginate: true },
  "/purchase": { endpoint: "purchases", rowPaths: ["items"], dates: "period", search: { key: "search", label: "Search" }, paginate: true },
  "/banking/payment": { endpoint: "payments", rowPaths: ["items"], dates: "period", search: { key: "search", label: "Search" }, paginate: true },
  "/banking/receipt": { endpoint: "receipts", rowPaths: ["items"], dates: "period", search: { key: "search", label: "Search" }, paginate: true },
  "/banking/contra": { endpoint: "contras", rowPaths: ["items"], dates: "period", search: { key: "search", label: "Search" }, paginate: true },
  "/vouchers/journal": { endpoint: "journals", rowPaths: ["items"], dates: "period", search: { key: "search", label: "Search" }, paginate: true },
  "/vouchers/credit-notes": { endpoint: "credit-notes", rowPaths: ["items"], dates: "period", search: { key: "search", label: "Search" }, paginate: true },
  "/vouchers/debit-notes": { endpoint: "debit-notes", rowPaths: ["items"], dates: "period", search: { key: "search", label: "Search" }, paginate: true },
  "/vouchers": { endpoint: "vouchers", rowPaths: ["items"], dates: "period", search: { key: "search", label: "Search" }, paginate: true },
  "/inventory/stock-summary": { endpoint: "inventory/stock-summary", rowPaths: ["items"], dates: "as_on", search: { key: "search", label: "Stock item" }, paginate: true },
  "/inventory/stock-movements": { endpoint: "inventory/stock-movements", rowPaths: ["items"], dates: "period", search: { key: "item", label: "Stock item" }, paginate: true },
  "/inventory/godowns": { endpoint: "inventory/godowns", rowPaths: ["godowns"], dates: "period" },
  "/inventory/valuation": { endpoint: "inventory/valuation", rowPaths: ["items"], dates: "as_on", search: { key: "search", label: "Stock item" }, paginate: true },
  "/reports/daybook": { endpoint: "reports/daybook", rowPaths: ["items"], dates: "period", paginate: true },
  "/reports/ledger": { endpoint: "vouchers", rowPaths: ["items"], dates: "period", search: { key: "ledger", label: "Ledger name" }, paginate: true },
  "/reports/trial-balance": { endpoint: "reports/trial-balance", rowPaths: ["groups"], dates: "period" },
  "/reports/profit-loss": { endpoint: "reports/profit-loss", rowPaths: ["direct_income", "direct_expense", "indirect_income", "indirect_expense"], dates: "period" },
  "/reports/balance-sheet": { endpoint: "reports/balance-sheet", rowPaths: ["liabilities", "assets", "unclassified"], dates: "as_on" },
  "/reports/cash-book": { endpoint: "reports/cash-book", rowPaths: ["books"], dates: "period" },
  "/reports/bank-book": { endpoint: "reports/bank-book", rowPaths: ["books"], dates: "period" },
  "/reports/receivables": { endpoint: "reports/receivables", rowPaths: ["parties"], dates: "as_on" },
  "/reports/payables": { endpoint: "reports/payables", rowPaths: ["parties"], dates: "as_on" },
  "/reports/sales-register": { endpoint: "reports/sales-register", rowPaths: ["items"], dates: "period", paginate: true },
  "/reports/purchase-register": { endpoint: "reports/purchase-register", rowPaths: ["items"], dates: "period", paginate: true },
  "/reports/stock": { endpoint: "reports/stock", rowPaths: ["groups"], dates: "period" },
};

/** Map path to the voucher family segment for the create endpoint (e.g. "/sales" -> "sales"). */
const VOUCHER_FAMILIES: Record<string, string> = {
  "/sales": "sales",
  "/purchase": "purchases",
  "/banking/payment": "payments",
  "/banking/receipt": "receipts",
  "/banking/contra": "contras",
  "/vouchers/journal": "journals",
  "/vouchers/credit-notes": "credit-notes",
  "/vouchers/debit-notes": "debit-notes",
  "/vouchers": "",
  "/reports/ledger": "",
};

const VOUCHER_DETAIL_VIEWS = new Set([
  ...Object.keys(VOUCHER_FAMILIES),
  "/reports/daybook",
  "/reports/sales-register",
  "/reports/purchase-register",
]);

const VOUCHER_IMPORT_SECTIONS: Record<string, { type: "journal" | "sales" | "purchase" | "credit-note" | "debit-note"; title: string }> = {
  "/sales": { type: "sales", title: "Sales vouchers" },
  "/purchase": { type: "purchase", title: "Purchase vouchers" },
  "/vouchers/journal": { type: "journal", title: "Journal vouchers" },
  "/vouchers/credit-notes": { type: "credit-note", title: "Credit notes" },
  "/vouchers/debit-notes": { type: "debit-note", title: "Debit notes" },
};

type DataRow = Record<string, unknown>;

function flattenScalars(value: Record<string, unknown>, prefix = ""): DataRow {
  const result: DataRow = {};
  for (const [key, child] of Object.entries(value)) {
    if (child === null || typeof child !== "object" || child instanceof Date) {
      result[prefix ? `${prefix}.${key}` : key] = child;
    } else if (!Array.isArray(child)) {
      Object.assign(result, flattenScalars(child as Record<string, unknown>, prefix ? `${prefix}.${key}` : key));
    }
  }
  return result;
}

function collectRows(data: Record<string, unknown>, paths: string[]): DataRow[] {
  const rows: DataRow[] = [];

  function visit(value: unknown, inherited: DataRow): void {
    if (Array.isArray(value)) {
      for (const item of value) visit(item, inherited);
      return;
    }
    if (value === null || typeof value !== "object") return;

    const record = value as Record<string, unknown>;
    const own = flattenScalars(record);
    const combined = { ...inherited, ...own };
    if (Object.keys(own).length) rows.push(combined);
    for (const child of Object.values(record)) {
      if (Array.isArray(child)) visit(child, combined);
    }
  }

  for (const path of paths) visit(data[path], {});
  return rows;
}

function formatValue(value: unknown): string {
  if (value === null || value === undefined || value === "") return "—";
  if (typeof value === "boolean") return value ? "Yes" : "No";
  if (typeof value === "number") return new Intl.NumberFormat(undefined, { maximumFractionDigits: 2 }).format(value);
  if (typeof value === "object") return JSON.stringify(value);
  return String(value);
}

function labelFor(key: string): string {
  return key
    .replaceAll(".", " ")
    .replace(/_/g, " ")
    .replace(/\b\w/g, (letter) => letter.toUpperCase());
}

function defaultColumnWidth(key: string): number {
  const normalized = key.toLowerCase().replace(/[^a-z0-9]/g, "");
  if (/(narration|description|particular|remarks|memo)/.test(normalized)) return 360;
  if (/(date|amount|balance|debit|credit|total|status)/.test(normalized)) return 128;
  if (/(name|ledger|party)/.test(normalized)) return 160;
  return 140;
}

export function LiveDataView({ path, title, initialSearch = "" }: { path: string; title: string; initialSearch?: string }) {
  const config = DATA_VIEWS[path];
  const isLedgerReport = path === "/reports/ledger";
  const { active, isPending: companiesPending, isError: companiesError } = useActiveCompany();
  const [from, setFrom] = useState("");
  const [to, setTo] = useState("");
  const [search, setSearch] = useState(initialSearch);
  const [applied, setApplied] = useState({ from: "", to: "", search: initialSearch.trim() });
  const [hasAppliedFilters, setHasAppliedFilters] = useState(false);
  const [filterError, setFilterError] = useState<string | null>(null);
  const [offset, setOffset] = useState(0);
  const [clientPage, setClientPage] = useState(1);
  const [columnWidths, setColumnWidths] = useState<Record<string, number>>({});
  const resizingColumn = useRef<{ key: string; startX: number; startWidth: number } | null>(null);
  const limit = DEFAULT_PAGE_SIZE;
  useEffect(() => {
    setSearch(initialSearch);
    setApplied((current) => ({ ...current, search: initialSearch.trim() }));
    setHasAppliedFilters(Boolean(initialSearch.trim()));
    setOffset(0);
    setClientPage(1);
  }, [initialSearch, path]);
  const params = new URLSearchParams();
  if (applied.from) params.set(config?.dates === "as_on" ? "as_on" : "from", applied.from);
  if (config?.dates === "period" && applied.to) params.set("to", applied.to);
  if (config?.search && applied.search) params.set(config.search.key, applied.search);
  if (config?.paginate) {
    params.set("limit", String(limit));
    params.set("offset", String(offset));
  }
  const queryString = params.toString();
  const query = useQuery({
    queryKey: ["companies", active?.id, config?.endpoint, queryString],
    enabled: Boolean(active && config && (config.search?.key !== "ledger" || (applied.search && hasAppliedFilters))),
    refetchOnWindowFocus: false,
    retry: (failureCount, error) => shouldRetryQuery(failureCount, error),
    queryFn: ({ signal }) =>
      apiRequest(`/companies/${active?.id}/${config?.endpoint}${queryString ? `?${queryString}` : ""}`, z.record(z.string(), z.unknown()), { signal }),
  });

  // Voucher CRUD state
  const isVoucherView = path in VOUCHER_FAMILIES;
  const canOpenVoucherDetail = VOUCHER_DETAIL_VIEWS.has(path);
  const voucherFamily = VOUCHER_FAMILIES[path] ?? null;
  const [createOpen, setCreateOpen] = useState(false);
  const [selectedGuid, setSelectedGuid] = useState<string | null>(null);
  const [detailOpen, setDetailOpen] = useState(false);
  const [toast, setToast] = useState<string | null>(null);
  const [pendingMutation, setPendingMutation] = useState<{ jobId: string; what: string } | null>(null);
  const toastTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const [editingMaster, setEditingMaster] = useState<DataRow | null>(null);
  const [createMasterOpen, setCreateMasterOpen] = useState(false);
  const [deletingMaster, setDeletingMaster] = useState<DataRow | null>(null);
  const deleteCatalogMaster = useDeleteCatalogMaster(active?.id ?? "none");
  const isCatalogCrud = config?.catalogCrud === true;
  const pendingJob = useQuery({
    queryKey: ["jobs", "detail", pendingMutation?.jobId],
    enabled: Boolean(pendingMutation?.jobId),
    queryFn: ({ signal }) => apiRequest(`/jobs/${pendingMutation?.jobId}`, jobSchema, { signal }),
    refetchInterval: (current) => {
      const currentStatus = current.state.data?.status;
      if (currentStatus === "SUCCEEDED" || currentStatus === "FAILED") return false;
      return currentStatus === "UNCERTAIN" ? 5_000 : 1_500;
    },
  });

  const showToast = useCallback((message: string, persistent = false) => {
    if (toastTimer.current) clearTimeout(toastTimer.current);
    toastTimer.current = null;
    setToast(message);
    if (!persistent) {
      toastTimer.current = setTimeout(() => {
        setToast(null);
        toastTimer.current = null;
      }, 6000);
    }
  }, []);

  useEffect(() => () => {
    if (toastTimer.current) clearTimeout(toastTimer.current);
  }, []);

  useEffect(() => {
    if (!pendingMutation) return;
    if (pendingJob.isError && !pendingJob.data) {
      showToast(`⚠ Could not verify ${pendingMutation.what} status. Check Jobs before retrying.`, true);
      return;
    }
    const job = pendingJob.data;
    if (!job) return;
    if (job.status === "SUCCEEDED") {
      showToast(`✓ ${pendingMutation.what} — succeeded`);
      setPendingMutation(null);
      void query.refetch();
    } else if (job.status === "FAILED") {
      showToast(`✗ ${pendingMutation.what} — failed: ${job.error ?? "unknown error"}`);
      setPendingMutation(null);
      void query.refetch();
    } else if (job.status === "UNCERTAIN") {
      showToast(`⚠ ${pendingMutation.what} — ${job.error ? job.error : "still uncertain; check Tally before retrying"}`, true);
    } else {
      showToast(`… ${pendingMutation.what} — waiting for Tally confirmation`, true);
    }
  }, [pendingJob.data, pendingJob.isError, pendingMutation, query.refetch, showToast]);

  // Fetch ledger names for the create/edit form autocomplete
  const ledgersQuery = useQuery({
    queryKey: ["companies", active?.id, "ledgers-for-form"],
    enabled: Boolean(active && ((isVoucherView && createOpen) || (canOpenVoucherDetail && detailOpen))),
    queryFn: ({ signal }) =>
      apiRequest(`/companies/${active?.id}/ledgers`, z.unknown(), { signal }),
  });
  const ledgerNames: string[] = (() => {
    const data = ledgersQuery.data;
    if (!data) return [];
    const arr = Array.isArray(data) ? data : (data as Record<string, unknown>)?.ledgers ?? (data as Record<string, unknown>)?.items ?? (data as Record<string, unknown>)?.data;
    if (!Array.isArray(arr)) return [];
    return arr.map((l: Record<string, unknown>) => String(l.name ?? "")).filter(Boolean);
  })();

  function handleResult(result: MutationResult, what: string) {
    if (result.status === "SUCCEEDED") {
      showToast(`✓ ${what} — succeeded`);
    } else if (result.status === "FAILED") {
      showToast(`✗ ${what} — failed: ${result.error ?? "unknown error"}`);
    } else {
      setPendingMutation({ jobId: result.job_id, what });
      showToast(`… ${what} — waiting for Tally confirmation`, true);
    }
    // Refetch the data
    void query.refetch();
  }

  if (!config) return <p className="text-sm text-destructive">This page is not connected to an API endpoint.</p>;

  const applyFilters = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (from && to && Date.parse(`${from}T00:00:00Z`) > Date.parse(`${to}T00:00:00Z`) &&
      (isLedgerReport || config.dates === "period")) {
      setFilterError("The start date must be on or before the end date.");
      return;
    }
    setFilterError(null);
    setOffset(0);
    setClientPage(1);
    setApplied({ from, to, search: search.trim() });
    setHasAppliedFilters(true);
  };
  const clearFilters = () => {
    setFrom("");
    setTo("");
    setSearch("");
    setOffset(0);
    setClientPage(1);
    setApplied({ from: "", to: "", search: "" });
    setHasAppliedFilters(false);
    setFilterError(null);
  };

  if (companiesPending) return <Skeleton className="h-48 w-full" />;
  if (companiesError) return <p role="alert" className="text-sm text-destructive">Could not load your companies. Refresh the page and try again.</p>;
  if (!active) {
    return (
      <Card><CardContent className="space-y-3 p-6">
        <p className="text-sm text-muted-foreground">Select a Tally company from the top bar to load its {title.toLowerCase()}.</p>
        <Button asChild variant="outline"><Link href="/companies">Manage companies</Link></Button>
      </CardContent></Card>
    );
  }

  const data = query.data;
  const rows = data ? collectRows(data, config.rowPaths) : [];
  const clientSlice = config.paginate ? null : paginateRows(rows, clientPage, limit);
  const visibleRows = clientSlice ? clientSlice.rows : rows;
  const columns = Array.from(new Set(rows.flatMap((row) => Object.keys(row)))).filter((column) => {
    const leaf = column.split(".").pop()?.toLowerCase().replace(/[_\s-]/g, "") ?? "";
    if (leaf === "guid" || leaf.endsWith("guid")) return false;
    if (!isVoucherView) return true;
    return !["iscancelled", "isoptional"].includes(leaf);
  });
  const tableWidth = columns.reduce((width, column) => width + (columnWidths[column] ?? defaultColumnWidth(column)), isCatalogCrud ? 96 : 0);
  const metrics = data
    ? Object.entries(data).filter(([key, value]) => !["limit", "offset"].includes(key) && (typeof value === "number" || typeof value === "boolean"))
    : [];
  const total = config.paginate && typeof data?.total === "number" ? data.total : rows.length;
  const currentPage = config.paginate ? Math.floor(offset / limit) + 1 : (clientSlice?.page ?? 1);

  return (
    <div className="space-y-4">
      {/* Toast notification */}
      {toast ? (
        <div className={`rounded-md border px-4 py-2 text-sm ${toast.startsWith("✓") ? "border-green-500/30 bg-green-50 text-green-700 dark:bg-green-900/10 dark:text-green-400" : toast.startsWith("⚠") || toast.startsWith("…") ? "border-warning/30 bg-warning/10" : "border-destructive/30 bg-destructive/5 text-destructive"}`}>
          {toast}
        </div>
      ) : null}

      <Card>
        <CardHeader className="flex flex-row items-center justify-between pb-3">
          <div>
            <CardTitle>{isLedgerReport && applied.search ? `${title} — ${applied.search}` : title}</CardTitle>
            <CardDescription>
              Live data from {active.display_name || active.name} via its Tally connector.
              {isLedgerReport ? " Uses the All Vouchers flow, with the selected ledger filter and the same detail, edit, and cancel actions." : null}
            </CardDescription>
          </div>
          {isVoucherView ? (
            <Button size="sm" onClick={() => setCreateOpen(true)}>
              + New {voucherFamily ? title.replace(/s$/, "") : "voucher"}
            </Button>
          ) : isCatalogCrud ? (
            <Button size="sm" onClick={() => setCreateMasterOpen(true)}>
              <Plus /> New {title.replace(/s$/, "")}
            </Button>
          ) : null}
        </CardHeader>
        <CardContent>
          {VOUCHER_IMPORT_SECTIONS[path] ? (
            <div className="mb-4 border-b pb-4">
              <VoucherImportSection
                companyId={active.id}
                voucherType={VOUCHER_IMPORT_SECTIONS[path].type}
                title={VOUCHER_IMPORT_SECTIONS[path].title}
                compact
              />
            </div>
          ) : null}
          <form onSubmit={applyFilters} className="flex flex-wrap items-end gap-3">
            {config.dates ? (
              <label className="grid gap-1 text-xs text-muted-foreground">
                {config.dates === "as_on" ? "As on" : "From"}
                <Input type="date" value={from} onChange={(event) => { setFrom(event.target.value); setFilterError(null); }} />
              </label>
            ) : null}
            {config.dates === "period" ? (
              <label className="grid gap-1 text-xs text-muted-foreground">
                To
                <Input type="date" value={to} onChange={(event) => { setTo(event.target.value); setFilterError(null); }} />
              </label>
            ) : null}
            {config.search ? (
              <label className="grid min-w-48 flex-1 gap-1 text-xs text-muted-foreground">
                {config.search.label}
                <Input
                  required={config.search.key === "ledger"}
                  value={search}
                  onChange={(event) => setSearch(event.target.value)}
                  placeholder={config.search.label}
                />
              </label>
            ) : null}
            <Button type="submit" disabled={query.isFetching}>Apply</Button>
            <Button type="button" variant="outline" onClick={clearFilters}>Clear</Button>
          </form>
          {filterError ? <p role="alert" className="mt-3 text-sm text-destructive">{filterError}</p> : null}
        </CardContent>
      </Card>

      {metrics.length ? (
        <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
          {metrics.map(([key, value]) => (
            <Card key={key}><CardContent className="p-4">
              <p className="text-xs text-muted-foreground">{labelFor(key)}</p>
              <p className="num mt-1 text-lg font-semibold">{formatValue(value)}</p>
            </CardContent></Card>
          ))}
        </div>
      ) : null}

      <Card>
        <CardContent className="p-0">
          {query.isLoading ? (
            <div className="space-y-3 p-5">
              <Skeleton className="h-5 w-48" />
              <Skeleton className="h-24 w-full" />
              {isLedgerReport ? <p role="status" className="text-sm text-muted-foreground">Waiting for Tally to return matching vouchers. Avoid clicking Apply repeatedly.</p> : null}
            </div>
          ) : null}
          {query.isError ? <p role="alert" className="p-5 text-sm text-destructive">{query.error.message}</p> : null}
          {!query.isLoading && !query.isError && rows.length === 0 ? (
            <p className="p-6 text-sm text-muted-foreground">
              {isLedgerReport && !hasAppliedFilters
                ? "Review the ledger and date range, then select Apply to request the statement from Tally."
                : config.search?.key === "ledger" && !applied.search
                ? "Enter a ledger name above and apply the filter to load its statement."
                : `No ${title.toLowerCase()} were returned for this company and period.`}
            </p>
          ) : null}
          {!query.isLoading && !query.isError && rows.length > 0 ? (
            <div className="overflow-x-auto">
              <table className="table-fixed text-left text-sm" style={{ width: `${tableWidth}px`, minWidth: "100%" }}>
                <colgroup>
                  {columns.map((column) => <col key={column} style={{ width: `${columnWidths[column] ?? defaultColumnWidth(column)}px` }} />)}
                  {isCatalogCrud ? <col style={{ width: "96px" }} /> : null}
                </colgroup>
                <thead className="border-b bg-muted/50 text-xs text-muted-foreground">
                  <tr>
                    {columns.map((column) => (
                      <th key={column} className="relative px-4 py-3 text-left font-medium">
                        <span className="block break-words pr-2">{labelFor(column)}</span>
                        <button
                          type="button"
                          role="separator"
                          aria-orientation="vertical"
                          aria-label={`Resize ${labelFor(column)} column`}
                          aria-valuenow={columnWidths[column] ?? defaultColumnWidth(column)}
                          className="absolute inset-y-0 right-0 w-2 cursor-col-resize touch-none hover:bg-primary/20 focus-visible:bg-primary/30"
                          onPointerDown={(event) => {
                            event.preventDefault();
                            resizingColumn.current = {
                              key: column,
                              startX: event.clientX,
                              startWidth: columnWidths[column] ?? defaultColumnWidth(column),
                            };
                            event.currentTarget.setPointerCapture(event.pointerId);
                          }}
                          onPointerMove={(event) => {
                            const resize = resizingColumn.current;
                            if (!resize) return;
                            const width = Math.min(600, Math.max(100, resize.startWidth + event.clientX - resize.startX));
                            setColumnWidths((current) => ({ ...current, [resize.key]: width }));
                          }}
                          onPointerUp={() => { resizingColumn.current = null; }}
                          onPointerCancel={() => { resizingColumn.current = null; }}
                          onKeyDown={(event) => {
                            if (event.key !== "ArrowLeft" && event.key !== "ArrowRight") return;
                            event.preventDefault();
                            const delta = event.key === "ArrowRight" ? 16 : -16;
                            setColumnWidths((current) => ({
                              ...current,
                              [column]: Math.min(600, Math.max(100, (current[column] ?? defaultColumnWidth(column)) + delta)),
                            }));
                          }}
                        />
                      </th>
                    ))}
                    {isCatalogCrud ? <th className="whitespace-nowrap px-4 py-3 font-medium">Actions</th> : null}
                  </tr>
                </thead>
                <tbody className="divide-y">
                  {visibleRows.map((row, index) => (
                    <tr
                      key={`${String(row.voucher_guid ?? row.guid ?? row.name ?? row.group ?? row.ledger ?? "row")}-${index}`}
                      className={canOpenVoucherDetail && row.guid ? "cursor-pointer hover:bg-muted/50" : "hover:bg-muted/30"}
                      onClick={canOpenVoucherDetail && row.guid ? () => { setSelectedGuid(String(row.guid)); setDetailOpen(true); } : undefined}
                    >
                      {columns.map((column) => <td key={column} className="break-words px-4 py-3 align-top [overflow-wrap:anywhere]">{formatValue(row[column])}</td>)}
                      {isCatalogCrud ? (
                        <td className="whitespace-nowrap px-4 py-2">
                          <Button
                            variant="ghost"
                            size="icon"
                            aria-label={`Edit ${String(row.name ?? "master")}`}
                            onClick={(event) => { event.stopPropagation(); setEditingMaster(row); }}
                          >
                            <Pencil />
                          </Button>
                          <Button
                            variant="ghost"
                            size="icon"
                            aria-label={`Delete ${String(row.name ?? "master")}`}
                            onClick={(event) => { event.stopPropagation(); setDeletingMaster(row); }}
                          >
                            <Trash2 />
                          </Button>
                        </td>
                      ) : null}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : null}
        </CardContent>
      </Card>

      {!query.isLoading && !query.isError && rows.length > 0 ? (
        <Pagination
          page={currentPage}
          pageSize={limit}
          itemCount={visibleRows.length}
          totalItems={total}
          loading={query.isFetching}
          onPageChange={(nextPage) => {
            if (config.paginate) setOffset((nextPage - 1) * limit);
            else setClientPage(nextPage);
          }}
        />
      ) : null}
      {/* Voucher create dialog */}
      {isVoucherView && active ? (
        <VoucherFormDialog
          companyId={active.id}
          family={voucherFamily || null}
          voucher={null}
          open={createOpen}
          ledgers={ledgerNames}
          onClose={() => setCreateOpen(false)}
          onResult={handleResult}
        />
      ) : null}

      {/* Voucher detail + edit + cancel dialog */}
      {canOpenVoucherDetail && active ? (
        <VoucherDetailDialog
          companyId={active.id}
          guid={selectedGuid}
          open={detailOpen}
          ledgers={ledgerNames}
          onClose={() => { setDetailOpen(false); setSelectedGuid(null); }}
          onResult={handleResult}
        />
      ) : null}
      {isCatalogCrud && active ? (
        <>
          <CatalogMasterDialog
            companyId={active.id}
            endpoint={config.endpoint}
            title={title.replace(/ies$/, "y").replace(/s$/, "")}
            master={editingMaster}
            open={createMasterOpen || editingMaster !== null}
            onClose={() => { setCreateMasterOpen(false); setEditingMaster(null); }}
            onResult={handleResult}
          />
          <ConfirmDialog
            open={deletingMaster !== null}
            title={`Delete ${String(deletingMaster?.name ?? "master")}?`}
            description="This removes the master from Tally. Tally may reject deletion if the master is in use."
            confirmLabel="Delete"
            destructive
            pending={deleteCatalogMaster.isPending}
            error={deleteCatalogMaster.error}
            onClose={() => { setDeletingMaster(null); deleteCatalogMaster.reset(); }}
            onConfirm={() => deletingMaster && deleteCatalogMaster.mutate(
              { endpoint: config.endpoint, name: String(deletingMaster.name ?? "") },
              { onSuccess: (result) => { handleResult(result, `Delete ${title.toLowerCase()} "${String(deletingMaster.name ?? "")}"`); setDeletingMaster(null); } },
            )}
          />
        </>
      ) : null}
    </div>
  );
}
