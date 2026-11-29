"use client";

import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { useState } from "react";

import { useAuditLogs } from "./api";

const PAGE_SIZE = 50;

function formatDate(value: string): string {
  return new Intl.DateTimeFormat(undefined, { dateStyle: "medium", timeStyle: "short" }).format(new Date(value));
}

export function AuditLogsView() {
  const [offset, setOffset] = useState(0);
  const query = useAuditLogs(offset);

  return (
    <Card>
      <CardHeader>
        <CardTitle>Recent audit events</CardTitle>
        <CardDescription>
          Successful authenticated changes and document downloads are recorded from now on. Request bodies and credentials are never stored; older actions are not available.
        </CardDescription>
      </CardHeader>
      <CardContent>
        {query.isPending ? <Skeleton className="h-28" /> : null}
        {query.isError ? (
          <div role="alert" className="space-y-2 text-sm text-destructive">
            <p>{query.error.message}</p>
            <Button variant="outline" size="sm" onClick={() => void query.refetch()}>Retry</Button>
          </div>
        ) : null}
        {query.isSuccess && query.data.items.length === 0 ? (
          <p className="text-sm text-muted-foreground">No audit events have been recorded yet.</p>
        ) : null}
        {query.isSuccess && query.data.items.length > 0 ? (
          <>
            <div className="overflow-x-auto">
              <table className="w-full min-w-[680px] text-left text-sm">
                <thead className="border-b bg-muted/50 text-xs text-muted-foreground">
                  <tr>
                    <th scope="col" className="px-3 py-2.5 font-medium">When</th>
                    <th scope="col" className="px-3 py-2.5 font-medium">User ID</th>
                    <th scope="col" className="px-3 py-2.5 font-medium">Action</th>
                    <th scope="col" className="px-3 py-2.5 font-medium">Resource</th>
                    <th scope="col" className="px-3 py-2.5 font-medium">Status</th>
                  </tr>
                </thead>
                <tbody className="divide-y">
                  {query.data.items.map((event) => (
                    <tr key={event.id}>
                      <td className="whitespace-nowrap px-3 py-3 text-muted-foreground">{formatDate(event.created_at)}</td>
                      <td className="max-w-44 truncate px-3 py-3 font-mono text-xs" title={event.actor_user_id}>{event.actor_user_id}</td>
                      <td className="px-3 py-3 font-medium">{event.action}</td>
                      <td className="max-w-96 truncate px-3 py-3 font-mono text-xs" title={event.resource}>
                        {event.resource}{event.resource_id ? ` · ${event.resource_id}` : ""}
                      </td>
                      <td className="px-3 py-3">{event.status_code}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <div className="mt-4 flex items-center justify-between text-sm text-muted-foreground">
              <span>{offset + 1}–{Math.min(offset + query.data.items.length, query.data.total)} of {query.data.total}</span>
              <div className="flex gap-2">
                <Button variant="outline" size="sm" disabled={offset === 0 || query.isFetching} onClick={() => setOffset(Math.max(0, offset - PAGE_SIZE))}>Previous</Button>
                <Button variant="outline" size="sm" disabled={offset + PAGE_SIZE >= query.data.total || query.isFetching} onClick={() => setOffset(offset + PAGE_SIZE)}>Next</Button>
              </div>
            </div>
          </>
        ) : null}
      </CardContent>
    </Card>
  );
}
