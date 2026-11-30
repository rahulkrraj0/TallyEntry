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

  const connector = active ? connectors.find((c) => c.id === active.connector_id) : undefined;

  if (active && !connector) return <Badge variant="warning">Company connector unavailable</Badge>;
  if (!active && connectors.length === 0) return <Badge variant="warning">No connector registered</Badge>;
  if (!active && connectors.length > 1) {
    const onlineCount = connectors.filter((item) => item.online && !item.revoked).length;
    return (
      <Badge variant={onlineCount > 0 ? "success" : "destructive"}>
        <span aria-hidden className={`size-1.5 rounded-full ${onlineCount > 0 ? "bg-success" : "bg-destructive"}`} />
        {onlineCount > 0 ? `${onlineCount} connector${onlineCount === 1 ? "" : "s"} online` : "All connectors offline"}
      </Badge>
    );
  }
  const displayedConnector = connector ?? connectors[0];
  if (!displayedConnector) return <Badge variant="warning">No connector registered</Badge>;
  if (displayedConnector.revoked) return <Badge variant="destructive">Connector revoked</Badge>;

  return (
    <Badge variant={displayedConnector.online ? "success" : "destructive"} title={displayedConnector.name}>
      <span aria-hidden className={`size-1.5 rounded-full ${displayedConnector.online ? "bg-success" : "bg-destructive"}`} />
      {displayedConnector.online ? "Connector online" : "Connector offline"}
    </Badge>
  );
}
