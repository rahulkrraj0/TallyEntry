"use client";

import { Pencil, Plus, RefreshCw, Search, Trash2 } from "lucide-react";
import Link from "next/link";
import { useMemo, useState } from "react";

import { ConfirmDialog } from "@/components/dialogs/confirm-dialog";
import { EmptyState } from "@/components/feedback/empty-state";
import { ErrorState } from "@/components/feedback/error-state";
import { PageHeader } from "@/components/layout/page-header";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import { useActiveCompany } from "@/features/companies/company-selector";
import { ApiError } from "@/lib/api/errors";
import type { MutationResult } from "@/lib/api/schemas";
import { formatAmount } from "@/lib/utils/amount";

import { useDeleteLedger, useLedgerGroups, useLedgers } from "./api";
import { LedgerFormDialog } from "./ledger-form-dialog";
import { filterSortPage, groupsOf, PAGE_SIZE, type SortKey } from "./list-state";
import type { Ledger } from "./normalize";

type Notice = { tone: "success" | "warning"; text: string };

function noticeFor(result: MutationResult, what: string): Notice {
  if (result.status === "UNCERTAIN") {
    return {
      tone: "warning",
      text: `${what}: Tally did not confirm in time, so it may or may not have been applied. The list below was refreshed from Tally. Check it before trying again, because repeating a create could make a duplicate.`,
    };
  }
  return { tone: "success", text: `${what}: done in Tally.` };
}

export function LedgersView() {
  const { active, isPending: companiesPending } = useActiveCompany();
  const ledgers = useLedgers(active?.id ?? null);
  const ledgerGroups = useLedgerGroups(active?.id ?? null);
  const del = useDeleteLedger(active?.id ?? "none");

  const [search, setSearch] = useState("");
  const [group, setGroup] = useState("");
  const [sort, setSort] = useState<SortKey>("name-asc");
  const [page, setPage] = useState(1);
  const [editing, setEditing] = useState<Ledger | null>(null);
  const [formOpen, setFormOpen] = useState(false);
  const [toDelete, setToDelete] = useState<Ledger | null>(null);
  const [notice, setNotice] = useState<Notice | null>(null);

  const all = ledgers.data?.ledgers ?? [];
  const groups = useMemo(() => groupsOf(all), [all]);
  const view = useMemo(() => filterSortPage(all, { search, group, sort, page }), [all, search, group, sort, page]);

  if (companiesPending) return <Skeleton className="h-40" />;

  if (!active) {
    return (
      <>
        <PageHeader title="Ledgers" />
        <EmptyState
          title="Choose a company first"
          description="Ledgers belong to a Tally company."
          action={
            <Button asChild size="sm">
              <Link href="/companies">Go to companies</Link>
            </Button>
          }
        />
      </>
    );
  }

  const offline = ledgers.error instanceof ApiError && ledgers.error.kind === "offline";

  return (
    <>
      <PageHeader
        title="Ledgers"
        description={`${active.display_name || active.name}. Read from and saved to Tally, which stays the source of truth.`}
        actions={
          <>
            <Button variant="outline" onClick={() => void ledgers.refetch()} disabled={ledgers.isFetching}>
              <RefreshCw className={ledgers.isFetching ? "animate-spin" : undefined} /> Refresh from Tally
            </Button>
            <Button
              onClick={() => {
                setEditing(null);
                setFormOpen(true);
              }}
              disabled={ledgers.isError}
            >
              <Plus /> New ledger
            </Button>
          </>
        }
      />

      {notice ? (
        <div
          role="status"
          className={`mb-4 flex items-start justify-between gap-3 rounded-md border px-3 py-2 text-sm ${
            notice.tone === "warning" ? "border-warning/30 bg-warning/10" : "border-success/25 bg-success/10"
          }`}
        >
          <p>{notice.text}</p>
          <button type="button" className="text-xs font-medium underline" onClick={() => setNotice(null)}>
            Dismiss
          </button>
        </div>
      ) : null}

      {ledgers.isPending ? (
        <div className="space-y-2">
          {Array.from({ length: 6 }, (_, i) => (
            <Skeleton key={i} className="h-10" />
          ))}
        </div>
      ) : ledgers.isError ? (
        <ErrorState error={ledgers.error} onRetry={() => void ledgers.refetch()} />
      ) : (
        <div className="space-y-3">
          <div className="no-print flex flex-wrap items-center gap-2">
            <div className="relative min-w-52 flex-1 sm:max-w-xs">
              <Search aria-hidden className="pointer-events-none absolute left-2.5 top-2.5 size-4 text-muted-foreground" />
              <Input
                aria-label="Search ledgers"
                placeholder="Search name or group"
                className="pl-8"
                value={search}
                onChange={(e) => {
                  setSearch(e.target.value);
                  setPage(1);
                }}
              />
            </div>
            <select
              aria-label="Filter by group"
              value={group}
              onChange={(e) => {
                setGroup(e.target.value);
                setPage(1);
              }}
              className="h-9 rounded-md border border-input bg-surface px-3 text-sm"
            >
              <option value="">All groups</option>
              {groups.map((g) => (
                <option key={g} value={g}>
                  {g}
                </option>
              ))}
            </select>
            <select
              aria-label="Sort ledgers"
              value={sort}
              onChange={(e) => setSort(e.target.value as SortKey)}
              className="h-9 rounded-md border border-input bg-surface px-3 text-sm"
            >
              <option value="name-asc">Name A to Z</option>
              <option value="name-desc">Name Z to A</option>
              <option value="balance-desc">Balance high to low</option>
              <option value="balance-asc">Balance low to high</option>
            </select>
          </div>

          {ledgers.data.skipped > 0 ? (
            <p className="text-xs text-warning">{ledgers.data.skipped} item(s) from Tally had no name and are not shown.</p>
          ) : null}

          {view.total === 0 ? (
            <EmptyState
              title={all.length === 0 ? "No ledgers in this company" : "No ledgers match"}
              description={all.length === 0 ? "Create the first one, or check that the right company is open in Tally." : "Try a different search or group."}
            />
          ) : (
            <div className="overflow-x-auto rounded-lg border bg-card shadow-card">
              <table className="w-full min-w-[560px] text-left text-sm">
                <thead className="border-b bg-muted/50 text-xs text-muted-foreground">
                  <tr>
                    <th scope="col" className="px-4 py-2.5 font-medium">Ledger</th>
                    <th scope="col" className="px-4 py-2.5 font-medium">Under group</th>
                    <th scope="col" className="px-4 py-2.5 text-right font-medium">Opening balance</th>
                    <th scope="col" className="no-print w-24 px-4 py-2.5 text-right font-medium">
                      <span className="sr-only">Actions</span>
                    </th>
                  </tr>
                </thead>
                <tbody className="divide-y">
                  {view.rows.map((l) => (
                    <tr key={l.id} className="hover:bg-muted/30">
                      <td className="px-4 py-2.5 font-medium">
                        <Link
                          href={`/reports/ledger?ledger=${encodeURIComponent(l.name)}`}
                          className="text-primary underline-offset-2 hover:underline"
                          aria-label={`View transactions for ${l.name}`}
                        >
                          {l.name}
                        </Link>
                      </td>
                      <td className="px-4 py-2.5 text-muted-foreground">{l.parentGroup || "—"}</td>
                      <td className="num px-4 py-2.5 text-right">{formatAmount(l.openingBalance)}</td>
                      <td className="no-print px-4 py-1.5 text-right">
                        <Button
                          variant="ghost"
                          size="icon"
                          aria-label={`Edit ${l.name}`}
                          onClick={() => {
                            setEditing(l);
                            setFormOpen(true);
                          }}
                        >
                          <Pencil />
                        </Button>
                        <Button variant="ghost" size="icon" aria-label={`Delete ${l.name}`} onClick={() => setToDelete(l)}>
                          <Trash2 />
                        </Button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}

          <div className="no-print flex items-center justify-between text-xs text-muted-foreground">
            <span>
              {view.total} {view.total === 1 ? "ledger" : "ledgers"}
              {view.total > PAGE_SIZE ? ` · page ${view.page} of ${view.pageCount}` : ""}
            </span>
            {view.pageCount > 1 ? (
              <div className="flex gap-2">
                <Button size="sm" variant="outline" disabled={view.page <= 1} onClick={() => setPage(view.page - 1)}>
                  Previous
                </Button>
                <Button size="sm" variant="outline" disabled={view.page >= view.pageCount} onClick={() => setPage(view.page + 1)}>
                  Next
                </Button>
              </div>
            ) : null}
          </div>
        </div>
      )}
      {offline ? <p className="mt-3 text-xs text-muted-foreground">Start the connector on the Tally computer, then refresh.</p> : null}

      <LedgerFormDialog
        companyId={active.id}
        ledger={editing}
        open={formOpen}
        groups={ledgerGroups.data?.groups ?? []}
        groupsLoading={ledgerGroups.isLoading}
        groupsError={ledgerGroups.error}
        onClose={() => setFormOpen(false)}
        onResult={(result, what) => setNotice(noticeFor(result, what))}
      />
      <ConfirmDialog
        open={toDelete !== null}
        title={`Delete “${toDelete?.name ?? ""}”?`}
        description="This deletes the ledger in Tally. Tally refuses if the ledger is used in vouchers; you will see its message."
        confirmLabel="Delete ledger"
        destructive
        pending={del.isPending}
        error={del.error}
        onClose={() => {
          setToDelete(null);
          del.reset();
        }}
        onConfirm={() =>
          toDelete &&
          del.mutate(toDelete.id, {
            onSuccess: (result) => {
              setNotice(noticeFor(result, `Delete ledger “${toDelete.name}”`));
              setToDelete(null);
            },
          })
        }
      />
    </>
  );
}
