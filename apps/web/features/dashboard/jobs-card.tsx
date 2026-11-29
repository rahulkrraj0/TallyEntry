"use client";

import { EmptyState } from "@/components/feedback/empty-state";
import { ErrorState } from "@/components/feedback/error-state";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";
import { useJobs } from "@/features/sync/api";
import { JobStatusBadge } from "@/features/sync/job-status-badge";
import { countJobs } from "@/features/sync/job-stats";
import { formatRelative } from "@/lib/utils/format";

function Stat({ label, value, tone }: { label: string; value: number; tone?: "warning" | "destructive" }) {
  return (
    <div className="rounded-md border bg-muted/40 px-3 py-2">
      <p className="text-[11px] text-muted-foreground">{label}</p>
      <p
        className={`num text-lg font-semibold ${
          value > 0 && tone === "warning" ? "text-warning" : value > 0 && tone === "destructive" ? "text-destructive" : ""
        }`}
      >
        {value}
      </p>
    </div>
  );
}

export function JobsCard() {
  const { data, isPending, isError, error, refetch } = useJobs({ limit: 50, offset: 0 });

  return (
    <Card>
      <CardHeader>
        <CardTitle>Jobs &amp; activity</CardTitle>
        <CardDescription>Latest 50 operations sent to Tally. Refreshes every 15 seconds.</CardDescription>
      </CardHeader>
      <CardContent className="space-y-4">
        {isPending ? (
          <Skeleton className="h-40" />
        ) : isError ? (
          <ErrorState error={error} onRetry={() => void refetch()} />
        ) : data.length === 0 ? (
          <EmptyState title="No jobs yet" description="Operations you run against Tally, such as creating a ledger, will appear here." />
        ) : (
          <>
            {(() => {
              const stats = countJobs(data);
              return (
                <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
                  <Stat label="Pending" value={stats.pending} />
                  <Stat label="Succeeded" value={stats.succeeded} />
                  <Stat label="Failed" value={stats.failed} tone="destructive" />
                  <Stat label="Uncertain" value={stats.uncertain} tone="warning" />
                </div>
              );
            })()}
            <ul className="divide-y">
              {data.slice(0, 5).map((job) => (
                <li key={job.id} className="flex items-center justify-between gap-3 py-2.5 first:pt-0 last:pb-0">
                  <div className="min-w-0">
                    <p className="truncate font-mono text-xs">{job.action}</p>
                    <p className="text-xs text-muted-foreground">{formatRelative(job.created_at)}</p>
                  </div>
                  <JobStatusBadge status={job.status} />
                </li>
              ))}
            </ul>
            {data.some((job) => job.status === "UNCERTAIN") ? (
              <p className="rounded-md bg-warning/10 px-3 py-2 text-xs text-warning">
                Some operations may or may not have been applied in Tally. Check Tally before repeating them.
              </p>
            ) : null}
          </>
        )}
      </CardContent>
    </Card>
  );
}
