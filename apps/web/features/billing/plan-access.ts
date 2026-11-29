export function hasActivePlan(
  status: string | undefined,
  expiresAt: string | null | undefined,
  now = Date.now(),
): boolean {
  if (status !== "active" || !expiresAt) return false;
  const expiry = Date.parse(expiresAt);
  return Number.isFinite(expiry) && expiry > now;
}
