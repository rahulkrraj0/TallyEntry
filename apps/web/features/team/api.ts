import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { z } from "zod";

import { apiRequest } from "@/lib/api/client";
import { NO_MUTATION_RETRY } from "@/lib/api/retry";
import { inviteSchema, memberSchema } from "@/lib/api/schemas";

const keys = { members: ["team", "members"] as const, invites: ["team", "invites"] as const };
const empty = z.null();

export function useMembers() {
  return useQuery({
    queryKey: keys.members,
    queryFn: ({ signal }) => apiRequest("/organizations/members", z.array(memberSchema), { signal }),
  });
}

/** Admin only: a 403 for members is expected and shown as such by the page. */
export function useInvites(enabled: boolean) {
  return useQuery({
    queryKey: keys.invites,
    enabled,
    queryFn: ({ signal }) => apiRequest("/organizations/invites", z.array(inviteSchema), { signal }),
  });
}

export function useCreateInvite() {
  const qc = useQueryClient();
  return useMutation({
    retry: NO_MUTATION_RETRY,
    mutationFn: (body: { email: string; role: "admin" | "member" }) =>
      apiRequest("/organizations/invites", inviteSchema, { method: "POST", body }),
    onSuccess: () => void qc.invalidateQueries({ queryKey: keys.invites }),
  });
}

export function useRevokeInvite() {
  const qc = useQueryClient();
  return useMutation({
    retry: NO_MUTATION_RETRY,
    mutationFn: (id: string) => apiRequest(`/organizations/invites/${id}`, empty, { method: "DELETE" }),
    onSuccess: () => void qc.invalidateQueries({ queryKey: keys.invites }),
  });
}

export function useChangeRole() {
  const qc = useQueryClient();
  return useMutation({
    retry: NO_MUTATION_RETRY,
    mutationFn: (v: { userId: string; role: "admin" | "member" }) =>
      apiRequest(`/organizations/members/${v.userId}`, memberSchema, { method: "PATCH", body: { role: v.role } }),
    onSuccess: () => void qc.invalidateQueries({ queryKey: keys.members }),
  });
}

export function useRemoveMember() {
  const qc = useQueryClient();
  return useMutation({
    retry: NO_MUTATION_RETRY,
    mutationFn: (userId: string) => apiRequest(`/organizations/members/${userId}`, empty, { method: "DELETE" }),
    onSuccess: () => void qc.invalidateQueries({ queryKey: keys.members }),
  });
}
