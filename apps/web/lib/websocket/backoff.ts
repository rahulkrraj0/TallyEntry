export interface BackoffOptions {
  baseMs?: number;
  maxMs?: number;
  /** Fraction (0..1) of random spread applied to each delay. */
  jitter?: number;
}

/**
 * Exponential backoff delay for reconnect attempt `attempt` (0-based).
 * Pure so it can be tested; pass a fixed `random` for deterministic output.
 *
 * Not wired to a socket yet: the backend exposes no browser WebSocket
 * (see docs/BACKEND_CONTRACT.md). The UI polls until that contract exists.
 */
export function backoffDelay(
  attempt: number,
  { baseMs = 500, maxMs = 30_000, jitter = 0.2 }: BackoffOptions = {},
  random: () => number = Math.random,
): number {
  const exp = Math.min(baseMs * 2 ** Math.max(0, attempt), maxMs);
  const spread = exp * jitter * (random() * 2 - 1);
  return Math.max(0, Math.round(Math.min(exp + spread, maxMs)));
}
