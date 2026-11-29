import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { z } from "zod";

import { apiRequest } from "@/lib/api/client";
import { queryKeys } from "@/lib/api/query-keys";
import { NO_MUTATION_RETRY } from "@/lib/api/retry";
import { connectorCreatedSchema, connectorSchema, pairingCodeIssuedSchema } from "@/lib/api/schemas";

/** Poll interval for connector status. The backend has no browser WebSocket yet (see BACKEND_CONTRACT.md). */
export const CONNECTOR_POLL_MS = 15_000;

/** GET /connectors */
export function useConnectors() {
  return useQuery({
    queryKey: queryKeys.connectors,
    queryFn: ({ signal }) => apiRequest("/connectors", z.array(connectorSchema), { signal }),
    refetchInterval: CONNECTOR_POLL_MS,
  });
}

/** POST /connectors (admin, verified email). The response carries the device token exactly once. */
export function useCreateConnector() {
  const qc = useQueryClient();
  return useMutation({
    retry: NO_MUTATION_RETRY,
    mutationFn: (name: string) => apiRequest("/connectors", connectorCreatedSchema, { method: "POST", body: { name } }),
    onSuccess: () => void qc.invalidateQueries({ queryKey: queryKeys.connectors }),
  });
}

/** POST /connectors/{id}/pairing-code (admin, verified email). Re-pairs the existing connector. */
export function useIssuePairingCode() {
  return useMutation({
    retry: NO_MUTATION_RETRY,
    mutationFn: (id: string) =>
      apiRequest(`/connectors/${id}/pairing-code`, pairingCodeIssuedSchema, { method: "POST" }),
  });
}

/** POST /connectors/{id}/revoke (admin). Drops a live connection immediately. */
export function useRevokeConnector() {
  const qc = useQueryClient();
  return useMutation({
    retry: NO_MUTATION_RETRY,
    mutationFn: (id: string) => apiRequest(`/connectors/${id}/revoke`, connectorSchema, { method: "POST" }),
    onSuccess: () => void qc.invalidateQueries({ queryKey: queryKeys.connectors }),
  });
}

/** PATCH /connectors/{id} (admin). Rename a connector. */
export function useRenameConnector() {
  const qc = useQueryClient();
  return useMutation({
    retry: NO_MUTATION_RETRY,
    mutationFn: ({ id, name }: { id: string; name: string }) =>
      apiRequest(`/connectors/${id}`, connectorSchema, { method: "PATCH", body: { name } }),
    onSuccess: () => void qc.invalidateQueries({ queryKey: queryKeys.connectors }),
  });
}

/** DELETE /connectors/{id} (admin). Permanently delete a revoked connector. */
export function useDeleteConnector() {
  const qc = useQueryClient();
  return useMutation({
    retry: NO_MUTATION_RETRY,
    mutationFn: (id: string) => apiRequest(`/connectors/${id}`, z.unknown(), { method: "DELETE" }),
    onSuccess: () => void qc.invalidateQueries({ queryKey: queryKeys.connectors }),
  });
}

const connectorTestSchema = z.object({
  success: z.boolean(),
  tested_at: z.string(),
  company_count: z.number(),
  message: z.string(),
});

export function useTestConnector() {
  const qc = useQueryClient();
  return useMutation({
    retry: NO_MUTATION_RETRY,
    mutationFn: (id: string) =>
      apiRequest(`/connectors/${id}/test`, connectorTestSchema, { method: "POST" }),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: queryKeys.connectors });
      void qc.invalidateQueries({ queryKey: queryKeys.companies });
    },
  });
}

const connectorLogSchema = z.array(z.object({
  event: z.string(),
  occurred_at: z.string(),
  message: z.string().nullable(),
}));

export function useConnectorLogs(id: string | null) {
  return useQuery({
    queryKey: ["connectors", id, "logs"],
    enabled: Boolean(id),
    queryFn: ({ signal }) =>
      apiRequest(`/connectors/${id}/logs?limit=50`, connectorLogSchema, { signal }),
  });
}
