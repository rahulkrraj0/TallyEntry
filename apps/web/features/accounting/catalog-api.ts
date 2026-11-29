import { useMutation, useQueryClient } from "@tanstack/react-query";

import { apiRequest } from "@/lib/api/client";
import { NO_MUTATION_RETRY } from "@/lib/api/retry";
import { mutationResultSchema } from "@/lib/api/schemas";

type CatalogWrite = { endpoint: string; name?: string; body?: Record<string, string | boolean> };

function useCatalogMutation(companyId: string, method: "POST" | "PATCH" | "DELETE") {
  const queryClient = useQueryClient();
  return useMutation({
    retry: NO_MUTATION_RETRY,
    mutationFn: ({ endpoint, name, body }: CatalogWrite) => {
      const path = `/companies/${companyId}/${endpoint}${name ? `/${encodeURIComponent(name)}` : ""}`;
      return apiRequest(path, mutationResultSchema, {
        method,
        ...(body ? { body } : {}),
      });
    },
    onSuccess: (_result, variables) => {
      void queryClient.invalidateQueries({ queryKey: ["companies", companyId, variables.endpoint] });
      void queryClient.invalidateQueries({ queryKey: ["jobs"] });
    },
  });
}

export function useCreateCatalogMaster(companyId: string) {
  return useCatalogMutation(companyId, "POST");
}

export function useUpdateCatalogMaster(companyId: string) {
  return useCatalogMutation(companyId, "PATCH");
}

export function useDeleteCatalogMaster(companyId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    retry: NO_MUTATION_RETRY,
    mutationFn: ({ endpoint, name }: CatalogWrite) =>
      apiRequest(`/companies/${companyId}/${endpoint}/${encodeURIComponent(name ?? "")}`, mutationResultSchema, { method: "DELETE" }),
    onSuccess: (_result, variables) => {
      void queryClient.invalidateQueries({ queryKey: ["companies", companyId, variables.endpoint] });
      void queryClient.invalidateQueries({ queryKey: ["jobs"] });
    },
  });
}
