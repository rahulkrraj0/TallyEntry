/** Auth endpoints where a 401 is a real answer (wrong password, bad token), not an expired session. */
const NO_REFRESH_PATHS = [
  "/auth/login",
  "/auth/register",
  "/auth/refresh",
  "/auth/logout",
  "/auth/mfa/verify",
  "/auth/forgot-password",
  "/auth/reset-password",
  "/auth/verify-email",
  "/auth/accept-invite",
  "/auth/invites/preview",
];

/**
 * Should a 401 on `path` trigger one silent session refresh and a retry?
 * Replaying is safe: the API rejects an expired access token before running any handler,
 * so a retried write cannot have been applied the first time.
 */
export function shouldAttemptRefresh(path: string): boolean {
  const clean = path.split("?")[0] ?? path;
  // "/auth/accept-invite/existing" is a signed-in call and may refresh; the public one may not.
  if (clean === "/auth/accept-invite/existing") return true;
  return !NO_REFRESH_PATHS.some((p) => clean === p || clean.startsWith(`${p}/`));
}
