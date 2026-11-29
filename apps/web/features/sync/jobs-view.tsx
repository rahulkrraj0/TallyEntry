"use client";

import { RefreshCw } from "lucide-react";
import { useState, type FormEvent } from "react";
import { useQueryClient } from "@tanstack/react-query";

import { ConfirmDialog } from "@/components/dialogs/confirm-dialog";
import { EmptyState } from "@/components/feedback/empty-state";
import { ErrorState } from "@/components/feedback/error-state";
import { PageHeader } from "@/components/layout/page-header";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import { FormError } from "@/features/auth/form-error";
import { formatDateTime } from "@/lib/utils/format";
import { Dialog } from "@/components/ui/dialog";

import { useCancelQueuedJob, useJobs, useResolveJob, useRetryJob } from "./api";
import { JobStatusBadge } from "./job-status-badge";
import { explainJobError } from "./job-explanation";

const PAGE_SIZE = 50;

export function JobsView() {
  const queryClient = useQueryClient();
  const [status, setStatus] = useState("");
  const [action, setAction] = useState("");
  const [from, setFrom] = useState("");
  const [to, setTo] = useState("");
  const [filters, setFilters] = useState({ status: "", action: "", from: "", to: "", offset: 0 });
  const [confirm, setConfirm] = useState<{ id: string; kind: "cancel" | "resolve"; status?: "SUCCEEDED" | "FAILED" } | null>(null);
  const [details, setDetails] = useState<{ action: string; error: string | null; status: string } | null>(null);
  const jobs = useJobs({ ...filters, limit: PAGE_SIZE });
  const retry = useRetryJob();
  const resolve = useResolveJob();
  const cancel = useCancelQueuedJob();
  const jobsData = jobs.data ?? [];

  function applyFilters(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setFilters({ status, action: action.trim(), from, to, offset: 0 });
  }

  return (
    <>
      <PageHeader
        title="Jobs & activity"
        description="Connector operations. Filter by status, action, or date. Refreshes every 15 seconds."
        actions={
          <>
            <Button variant="outline" title="Refresh all currently active data views from their sources" onClick={() => void queryClient.invalidateQueries()} disabled={jobs.isFetching}>
              <RefreshCw /> Sync now
            </Button>
            <Button variant="outline" onClick={() => void jobs.refetch()} disabled={jobs.isFetching}>
              <RefreshCw className={jobs.isFetching ? "animate-spin" : undefined} /> Refresh
            </Button>
          </>
        }
      />
      <form onSubmit={applyFilters} className="mb-4 flex flex-wrap items-end gap-3 rounded-lg border bg-card p-4">
        <label className="grid gap-1 text-xs text-muted-foreground">
          Status
          <select className="h-9 rounded-md border border-input bg-background px-3 text-sm" value={status} onChange={(e) => setStatus(e.target.value)}>
            <option value="">All statuses</option>
            {["QUEUED", "SENT", "ACCEPTED", "SUCCEEDED", "FAILED", "UNCERTAIN"].map((item) => <option key={item}>{item}</option>)}
          </select>
        </label>
        <label className="grid min-w-40 gap-1 text-xs text-muted-foreground">
          Action
          <Input value={action} onChange={(e) => setAction(e.target.value)} placeholder="e.g. voucher.create" />
        </label>
        <label className="grid gap-1 text-xs text-muted-foreground">From<Input type="date" value={from} onChange={(e) => setFrom(e.target.value)} /></label>
        <label className="grid gap-1 text-xs text-muted-foreground">To<Input type="date" value={to} onChange={(e) => setTo(e.target.value)} /></label>
        <Button type="submit" disabled={jobs.isFetching}>Apply</Button>
      </form>
      {retry.isError ? <FormError error={retry.error} /> : null}
      {resolve.isError ? <FormError error={resolve.error} /> : null}
      {cancel.isError ? <FormError error={cancel.error} /> : null}
      {jobsData.some((job) => job.status === "UNCERTAIN") ? (
        <p role="alert" className="mb-4 rounded-md border border-warning/30 bg-warning/10 px-3 py-2 text-sm">
          Some operations need review. Check Tally before resolving their status here; resolving a job changes only TallyEntry’s history, not Tally.
        </p>
      ) : null}
      {jobs.isPending ? (
        <Skeleton className="h-48" />
      ) : jobs.isError ? (
        <ErrorState error={jobs.error} onRetry={() => void jobs.refetch()} />
      ) : jobsData.length === 0 ? (
        <EmptyState title="No jobs yet" description="Creating, editing or deleting a ledger will show up here." />
      ) : (
        <div className="overflow-x-auto rounded-lg border bg-card shadow-card">
          <table className="w-full min-w-[850px] text-left text-sm">
            <thead className="border-b bg-muted/50 text-xs text-muted-foreground">
              <tr>
                <th scope="col" className="px-4 py-2.5 font-medium">Operation</th>
                <th scope="col" className="px-4 py-2.5 font-medium">Status</th>
                <th scope="col" className="px-4 py-2.5 font-medium">Started</th>
                <th scope="col" className="px-4 py-2.5 font-medium">Finished</th>
                <th scope="col" className="px-4 py-2.5 font-medium">Message</th>
                <th scope="col" className="px-4 py-2.5 font-medium">Actions</th>
              </tr>
            </thead>
            <tbody className="divide-y">
              {jobsData.map((job) => (
                <tr key={job.id}>
                  <td className="px-4 py-2.5 font-mono text-xs">{job.action}</td>
                  <td className="px-4 py-2.5">
                    <JobStatusBadge status={job.status} />
                  </td>
                  <td className="num px-4 py-2.5 text-muted-foreground">{formatDateTime(job.created_at)}</td>
                  <td className="num px-4 py-2.5 text-muted-foreground">{formatDateTime(job.finished_at)}</td>
                  <td className="max-w-xs px-4 py-2.5 text-muted-foreground">
                    {job.error ? (
                      <button
                        type="button"
                        className="max-w-full truncate text-left underline decoration-dotted underline-offset-2 hover:text-foreground focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2"
                        title="View full operation details"
                        onClick={() => setDetails({ action: job.action, error: job.error, status: job.status })}
                      >
                        {job.error}
                      </button>
                    ) : "—"}
                  </td>
                  <td className="px-4 py-2.5">
                    <div className="flex flex-wrap gap-1">
                      {job.status === "FAILED" ? (
                        <Button size="sm" variant="outline" disabled={retry.isPending} onClick={() => retry.mutate(job.id)}>Retry</Button>
                      ) : null}
                      {job.status === "UNCERTAIN" ? (
                        <>
                          <Button size="sm" variant="outline" onClick={() => setConfirm({ id: job.id, kind: "resolve", status: "SUCCEEDED" })}>Mark successful</Button>
                          <Button size="sm" variant="outline" onClick={() => setConfirm({ id: job.id, kind: "resolve", status: "FAILED" })}>Mark failed</Button>
                        </>
                      ) : null}
                      {job.status === "QUEUED" ? (
                        <Button size="sm" variant="outline" onClick={() => setConfirm({ id: job.id, kind: "cancel" })}>Cancel</Button>
                      ) : null}
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {!jobs.isPending && !jobs.isError ? (
        <div className="flex items-center justify-between text-sm text-muted-foreground">
          <span>Showing {jobsData.length ? filters.offset + 1 : 0}–{filters.offset + jobsData.length}</span>
          <div className="flex gap-2">
            <Button variant="outline" size="sm" disabled={filters.offset === 0 || jobs.isFetching} onClick={() => setFilters((f) => ({ ...f, offset: Math.max(0, f.offset - PAGE_SIZE) }))}>Previous</Button>
            <Button variant="outline" size="sm" disabled={jobsData.length < PAGE_SIZE || jobs.isFetching} onClick={() => setFilters((f) => ({ ...f, offset: f.offset + PAGE_SIZE }))}>Next</Button>
          </div>
        </div>
      ) : null}
      <ConfirmDialog
        open={confirm !== null}
        title={confirm?.kind === "cancel" ? "Cancel queued job?" : `Mark job ${confirm?.status === "SUCCEEDED" ? "successful" : "failed"}?`}
        description={confirm?.kind === "cancel"
          ? "The operation will be removed only if it has not started sending to Tally."
          : "Only resolve an uncertain job after checking its outcome directly in Tally."}
        confirmLabel={confirm?.kind === "cancel" ? "Cancel job" : "Resolve job"}
        destructive={confirm?.kind === "cancel" || confirm?.status === "FAILED"}
        pending={cancel.isPending || resolve.isPending}
        error={confirm?.kind === "cancel" ? cancel.error : resolve.error}
        onClose={() => { setConfirm(null); cancel.reset(); resolve.reset(); }}
        onConfirm={() => {
          if (!confirm) return;
          if (confirm.kind === "cancel") {
            cancel.mutate(confirm.id, { onSuccess: () => { setConfirm(null); void jobs.refetch(); } });
          } else if (confirm.status) {
            resolve.mutate({ id: confirm.id, status: confirm.status }, { onSuccess: () => { setConfirm(null); void jobs.refetch(); } });
          }
        }}
      />
      <Dialog
        open={details !== null}
        onClose={() => setDetails(null)}
        title={details ? explainJobError(details.error).title : "Operation details"}
        description={details ? `${details.action} · ${details.status}` : undefined}
        className="max-w-2xl"
      >
        {details ? (
          <div className="space-y-4">
            <p className="text-sm leading-6 text-muted-foreground">{explainJobError(details.error).guidance}</p>
            <div className="space-y-1">
              <p className="text-xs font-medium">Connector message</p>
              <pre className="max-h-64 overflow-auto whitespace-pre-wrap break-words rounded-md border bg-muted/40 p-3 font-mono text-xs leading-5">
                {details.error}
              </pre>
            </div>
            <div className="flex justify-end">
              <Button variant="outline" onClick={() => setDetails(null)}>Close</Button>
            </div>
          </div>
        ) : null}
      </Dialog>
    </>
  );
}
