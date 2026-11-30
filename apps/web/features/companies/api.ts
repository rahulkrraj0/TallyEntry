import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { z } from "zod";

import { apiRequest } from "@/lib/api/client";
import { queryKeys } from "@/lib/api/query-keys";
import { NO_MUTATION_RETRY } from "@/lib/api/retry";
import { companySchema } from "@/lib/api/schemas";

/** GET /companies */
export function useCompanies() {
  return useQuery({
    queryKey: queryKeys.companies,
    queryFn: ({ signal }) => apiRequest("/companies", z.array(companySchema), { signal }),
  });
}

/** POST /connectors/{id}/companies/discover: asks Tally (through the connector) which companies exist. */
export function useDiscoverCompanies() {
  const qc = useQueryClient();
  return useMutation({
    retry: NO_MUTATION_RETRY,
    mutationFn: (connectorId: string) =>
      apiRequest(`/connectors/${connectorId}/companies/discover`, z.array(companySchema), { method: "POST" }),
    onSuccess: (companies, connectorId) => qc.setQueryData(queryKeys.companies, (old: unknown) => {
      // Replace this connector's inventory so companies closed in Tally stop being selectable.
      const kept = Array.isArray(old) ? old.filter((c: { connector_id: string }) => c.connector_id !== connectorId) : [];
      return [...kept, ...companies];
    }),
  });
}

/** DELETE /companies/{id}: unlinks the locally discovered company; it does not delete anything from Tally. */
export function useDeleteCompany() {
  const qc = useQueryClient();
  return useMutation({
    retry: NO_MUTATION_RETRY,
    mutationFn: (companyId: string) => apiRequest(`/companies/${companyId}`, z.unknown(), { method: "DELETE" }),
    onSuccess: () => void qc.invalidateQueries({ queryKey: queryKeys.companies }),
  });
}

export function useUpdateCompany() {
  const qc = useQueryClient();
  return useMutation({
    retry: NO_MUTATION_RETRY,
    mutationFn: ({ id, ...body }: {
      id: string;
      display_name: string | null;
      gstin: string | null;
      gst_state: string | null;
      gst_registration_type: string | null;
    }) => apiRequest(`/companies/${id}`, companySchema, { method: "PATCH", body }),
    onSuccess: () => void qc.invalidateQueries({ queryKey: queryKeys.companies }),
  });
}

export function useAssignCompanyConnector() {
  const qc = useQueryClient();
  return useMutation({
    retry: NO_MUTATION_RETRY,
    mutationFn: ({ companyId, connectorId }: { companyId: string; connectorId: string }) =>
      apiRequest(`/companies/${companyId}/connector`, companySchema, {
        method: "PATCH",
        body: { connector_id: connectorId },
      }),
    onSuccess: () => void qc.invalidateQueries({ queryKey: queryKeys.companies }),
  });
}
