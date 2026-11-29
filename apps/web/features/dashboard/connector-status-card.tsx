"use client";

import Link from "next/link";

import { EmptyState } from "@/components/feedback/empty-state";
import { ErrorState } from "@/components/feedback/error-state";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";
import { useConnectors } from "@/features/connectors/api";
import { formatRelative } from "@/lib/utils/format";

export function ConnectorStatusCard() {
  const { data, isPending, isError, error, refetch } = useConnectors();

  return (
    <Card>
      <CardHeader>
        <CardTitle>Connector status</CardTitle>
        <CardDescription>Windows connectors linked to your organization. Refreshes every 15 seconds.</CardDescription>
      </CardHeader>
      <CardContent>
        {isPending ? (
          <div className="space-y-2">
            <Skeleton className="h-10" />
            <Skeleton className="h-10" />
          </div>
        ) : isError ? (
          <ErrorState error={error} onRetry={() => void refetch()} />
        ) : data.length === 0 ? (
          <EmptyState
            title="No connector registered"
            description="Register the TallyEntry connector on the Windows machine that runs Tally."
            action={
              <Button asChild size="sm" variant="outline">
                <Link href="/connectors">Open connectors</Link>
              </Button>
            }
          />
        ) : (
          <ul className="divide-y">
            {data.map((connector) => (
              <li key={connector.id} className="flex items-center justify-between gap-3 py-2.5 first:pt-0 last:pb-0">
                <div className="min-w-0">
                  <p className="truncate text-sm font-medium">{connector.name}</p>
                  <p className="text-xs text-muted-foreground">Last seen {formatRelative(connector.last_seen_at)}</p>
                </div>
                {connector.revoked ? (
                  <Badge variant="destructive">Revoked</Badge>
                ) : (
                  <Badge variant={connector.online ? "success" : "destructive"}>{connector.online ? "Online" : "Offline"}</Badge>
                )}
              </li>
            ))}
          </ul>
        )}
      </CardContent>
    </Card>
  );
}
