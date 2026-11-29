"use client";

import { Badge } from "@/components/ui/badge";
import { Skeleton } from "@/components/ui/skeleton";
import { useActiveCompany } from "@/features/companies/company-selector";

import { useConnectors } from "./api";

/** Online/offline state of the connector assigned to the active company (polled; no browser WebSocket yet). */
export function ConnectorStatusPill() {
  const { active } = useActiveCompany();
  const { data: connectors, isPending, isError } = useConnectors();

  if (isPending) return <Skeleton className="h-6 w-24" />;
  if (isError) return <Badge variant="warning">Status unknown</Badge>;

  const connector = active
    ? connectors.find((c) => c.id === active.connector_id)
    : connectors.length === 1
      ? connectors[0]
      : undefined;

  if (!connector) return null;
  if (connector.revoked) return <Badge variant="destructive">Connector revoked</Badge>;

  return (
    <Badge variant={connector.online ? "success" : "destructive"} title={connector.name}>
      <span aria-hidden className={`size-1.5 rounded-full ${connector.online ? "bg-success" : "bg-destructive"}`} />
      {connector.online ? "Connector online" : "Connector offline"}
    </Badge>
  );
}
