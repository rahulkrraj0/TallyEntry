import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { apiRequest } from "@/lib/api/client";
import { queryKeys } from "@/lib/api/query-keys";
import { NO_MUTATION_RETRY } from "@/lib/api/retry";
import {
  invitePreviewSchema,
  loginResultSchema,
  messageSchema,
  mfaEnabledSchema,
  mfaSetupSchema,
  sessionSchema,
  type Session,
} from "@/lib/api/schemas";
import { useWorkspaceStore } from "@/stores/workspace-store";

/** GET /auth/me. A 401 here means "not signed in". */
export function useSession() {
  return useQuery({
    queryKey: queryKeys.session,
    queryFn: ({ signal }) => apiRequest("/auth/me", sessionSchema, { signal }),
    staleTime: 60_000,
    retry: false,
  });
}

export function useUpdateProfile() {
  const qc = useQueryClient();
  return useMutation({
    retry: NO_MUTATION_RETRY,
    mutationFn: (body: { full_name: string; contact_phone: string | null }) =>
      apiRequest("/auth/profile", sessionSchema, { method: "PATCH", body }),
    onSuccess: (session) => qc.setQueryData(queryKeys.session, session),
  });
}

/** Drop everything cached for a previous user/organization and store the new session. */
function startSession(qc: ReturnType<typeof useQueryClient>, session: Session): void {
  qc.clear();
  useWorkspaceStore.getState().setActiveCompanyId(null);
  qc.setQueryData(queryKeys.session, session);
}

/** Result is a finished session, or `mfa_required` with a token for the second step. */
export function useLogin() {
  const qc = useQueryClient();
  return useMutation({
    retry: NO_MUTATION_RETRY,
    mutationFn: (body: { email: string; password: string }) =>
      apiRequest("/auth/login", loginResultSchema, { method: "POST", body }),
    onSuccess: (result) => {
      if (!result.mfa_required) {
        startSession(qc, { user: result.user, organization: result.organization, organizations: result.organizations });
      }
    },
  });
}

export function useMfaVerify() {
  const qc = useQueryClient();
  return useMutation({
    retry: NO_MUTATION_RETRY,
    mutationFn: (body: { mfa_token: string; code?: string; recovery_code?: string }) =>
      apiRequest("/auth/mfa/verify", loginResultSchema, { method: "POST", body }),
    onSuccess: (result) => {
      if (!result.mfa_required) {
        startSession(qc, { user: result.user, organization: result.organization, organizations: result.organizations });
      }
    },
  });
}

export function useRegister() {
  const qc = useQueryClient();
  return useMutation({
    retry: NO_MUTATION_RETRY,
    mutationFn: (body: { full_name: string; organization_name: string; email: string; contact_phone: string; password: string; referral_code?: string }) =>
      apiRequest("/auth/register", sessionSchema, { method: "POST", body }),
    onSuccess: (session) => startSession(qc, session),
  });
}

export function useLogout() {
  const qc = useQueryClient();
  return useMutation({
    retry: NO_MUTATION_RETRY,
    mutationFn: () => apiRequest("/auth/logout", messageSchema, { method: "POST" }),
    onSettled: () => {
      qc.clear();
      useWorkspaceStore.getState().setActiveCompanyId(null);
    },
  });
}

export function useSwitchOrganization() {
  const qc = useQueryClient();
  return useMutation({
    retry: NO_MUTATION_RETRY,
    mutationFn: (organization_id: string) =>
      apiRequest("/auth/switch-organization", sessionSchema, { method: "POST", body: { organization_id } }),
    onSuccess: (session) => startSession(qc, session), // companies, connectors and jobs belong to the old organization
  });
}

export function useForgotPassword() {
  return useMutation({
    retry: NO_MUTATION_RETRY,
    mutationFn: (body: { email: string }) => apiRequest("/auth/forgot-password", messageSchema, { method: "POST", body }),
  });
}

export function useResetPassword() {
  return useMutation({
    retry: NO_MUTATION_RETRY,
    mutationFn: (body: { token: string; password: string }) =>
      apiRequest("/auth/reset-password", messageSchema, { method: "POST", body }),
  });
}

export function useVerifyEmail() {
  const qc = useQueryClient();
  return useMutation({
    retry: NO_MUTATION_RETRY,
    mutationFn: (token: string) => apiRequest("/auth/verify-email", messageSchema, { method: "POST", body: { token } }),
    onSuccess: () => void qc.invalidateQueries({ queryKey: queryKeys.session }),
  });
}

export function useResendVerification() {
  return useMutation({
    retry: NO_MUTATION_RETRY,
    mutationFn: () => apiRequest("/auth/resend-verification", messageSchema, { method: "POST" }),
  });
}

export function useMfaSetup() {
  return useMutation({
    retry: NO_MUTATION_RETRY,
    mutationFn: () => apiRequest("/auth/mfa/setup", mfaSetupSchema, { method: "POST" }),
  });
}

export function useMfaEnable() {
  const qc = useQueryClient();
  return useMutation({
    retry: NO_MUTATION_RETRY,
    mutationFn: (code: string) => apiRequest("/auth/mfa/enable", mfaEnabledSchema, { method: "POST", body: { code } }),
    onSuccess: () => void qc.invalidateQueries({ queryKey: queryKeys.session }),
  });
}

export function useMfaDisable() {
  const qc = useQueryClient();
  return useMutation({
    retry: NO_MUTATION_RETRY,
    mutationFn: (body: { password: string; code?: string; recovery_code?: string }) =>
      apiRequest("/auth/mfa/disable", messageSchema, { method: "POST", body }),
    onSuccess: () => void qc.invalidateQueries({ queryKey: queryKeys.session }),
  });
}

export function useInvitePreview(token: string | null) {
  return useQuery({
    queryKey: ["invite-preview", token],
    queryFn: ({ signal }) =>
      apiRequest(`/auth/invites/preview?token=${encodeURIComponent(token ?? "")}`, invitePreviewSchema, { signal }),
    enabled: Boolean(token),
    retry: false,
  });
}

export function useAcceptInviteNew() {
  const qc = useQueryClient();
  return useMutation({
    retry: NO_MUTATION_RETRY,
    mutationFn: (body: { token: string; full_name: string; password: string }) =>
      apiRequest("/auth/accept-invite", sessionSchema, { method: "POST", body }),
    onSuccess: (session) => startSession(qc, session),
  });
}

export function useAcceptInviteExisting() {
  const qc = useQueryClient();
  return useMutation({
    retry: NO_MUTATION_RETRY,
    mutationFn: (token: string) =>
      apiRequest("/auth/accept-invite/existing", sessionSchema, { method: "POST", body: { token } }),
    onSuccess: (session) => startSession(qc, session),
  });
}
