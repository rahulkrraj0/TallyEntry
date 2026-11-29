import { useQuery } from "@tanstack/react-query";
import { z } from "zod";

import { apiRequest } from "@/lib/api/client";

const auditLogSchema = z.object({
  id: z.string(),
  actor_user_id: z.string(),
  action: z.string(),
  resource: z.string(),
  resource_id: z.string().nullable(),
  company_id: z.string().nullable(),
  status_code: z.number(),
  created_at: z.string(),
});

export const auditLogPageSchema = z.object({
  items: z.array(auditLogSchema),
  total: z.number(),
  limit: z.number(),
  offset: z.number(),
});

export function useAuditLogs(offset: number) {
  const params = new URLSearchParams({ limit: "50", offset: String(offset) });
  return useQuery({
    queryKey: ["audit-logs", offset],
    queryFn: ({ signal }) => apiRequest(`/audit-logs?${params}`, auditLogPageSchema, { signal }),
  });
}
