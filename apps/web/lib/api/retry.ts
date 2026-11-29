import { isApiError } from "./errors.ts";

const MAX_QUERY_RETRIES = 2;
const BASE_DELAY_MS = 1000;
const MAX_DELAY_MS = 8000;

/**
 * Retry policy for READ queries only.
 *
 * - Transient transport / 5xx errors are retried a couple of times.
 * - Offline connector (503), connector timeout (504), auth and validation errors are not:
 *   retrying will not help and a 504 already waited for the connector.
 * - Mutations must never be retried automatically. Use `NO_MUTATION_RETRY`.
 */
export function shouldRetryQuery(failureCount: number, error: unknown): boolean {
  if (failureCount >= MAX_QUERY_RETRIES) return false;
  if (!isApiError(error)) return false;
  return error.kind === "network" || error.kind === "server";
}

export function queryRetryDelay(attempt: number): number {
  return Math.min(BASE_DELAY_MS * 2 ** attempt, MAX_DELAY_MS);
}

/** Writes can create duplicates in Tally if replayed; never auto-retry them. */
export const NO_MUTATION_RETRY = false as const;
