import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { z } from "zod";

import { apiRequest } from "@/lib/api/client";
import { queryKeys } from "@/lib/api/query-keys";
import { NO_MUTATION_RETRY } from "@/lib/api/retry";
import { jobSchema } from "@/lib/api/schemas";

export const JOBS_POLL_MS = 15_000;

/** GET /jobs (latest 50 for the organization; the API has no filtering or pagination yet). */
export interface JobFilters {
  status?: string;
  action?: string;
  from?: string;
  to?: string;
  limit: number;
  offset: number;
}

export function useJobs(filters: JobFilters) {
  const params = new URLSearchParams({ limit: String(filters.limit), offset: String(filters.offset) });
  if (filters.status) params.set("status", filters.status);
  if (filters.action) params.set("action", filters.action);
  if (filters.from) params.set("from", filters.from);
  if (filters.to) params.set("to", filters.to);
  return useQuery({
    queryKey: [...queryKeys.jobs, filters],
    queryFn: ({ signal }) => apiRequest(`/jobs?${params}`, z.array(jobSchema), { signal }),
    refetchInterval: JOBS_POLL_MS,
  });
}

function useJobMutation<T>(path: (value: T) => string, method: "POST" | "DELETE", body?: (value: T) => unknown) {
  const queryClient = useQueryClient();
  return useMutation({
    retry: NO_MUTATION_RETRY,
    mutationFn: (value: T) => apiRequest(path(value), method === "POST" ? jobSchema : z.unknown(), {
      method,
      ...(body ? { body: body(value) } : {}),
    }),
    onSuccess: () => void queryClient.invalidateQueries({ queryKey: queryKeys.jobs }),
  });
}

export function useRetryJob() {
  return useJobMutation((id: string) => `/jobs/${id}/retry`, "POST");
}

export function useResolveJob() {
  return useJobMutation(
    (value: { id: string; status: "SUCCEEDED" | "FAILED" }) => `/jobs/${value.id}/resolve`,
    "POST",
    (value) => ({ status: value.status }),
  );
}

export function useCancelQueuedJob() {
  return useJobMutation((id: string) => `/jobs/${id}/cancel`, "POST");
}
