export type ApiErrorKind =
  | "unauthorized"
  | "payment_required"
  | "forbidden"
  | "not_found"
  | "conflict"
  | "validation"
  | "offline"
  | "timeout"
  | "bad_gateway"
  | "server"
  | "network"
  | "aborted"
  | "unknown";

export class ApiError extends Error {
  readonly status: number;
  readonly kind: ApiErrorKind;
  readonly body: unknown;

  constructor(message: string, status: number, kind: ApiErrorKind, body: unknown = null) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.kind = kind;
    this.body = body;
  }
}

/** Map an HTTP status to the error kinds the backend actually produces. */
export function kindFromStatus(status: number): ApiErrorKind {
  if (status === 401) return "unauthorized";
  if (status === 402) return "payment_required";
  if (status === 403) return "forbidden";
  if (status === 404) return "not_found";
  if (status === 409) return "conflict";
  if (status === 400 || status === 422) return "validation";
  if (status === 502) return "bad_gateway";
  if (status === 503) return "offline"; // connector offline
  if (status === 504) return "timeout"; // connector did not respond
  if (status >= 500) return "server";
  return "unknown";
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

/**
 * Pull a human-readable message out of the shapes the backend returns:
 * - `{ detail: string }`                       (HTTPException)
 * - `{ detail: [{ loc, msg }] }`               (request validation)
 * - `{ job_id, status, error }`                (failed ledger mutation, HTTP 422)
 */
export function extractMessage(body: unknown, fallback: string): string {
  if (!isRecord(body)) return fallback;

  const { detail, error } = body;
  if (typeof detail === "string" && detail) return detail;

  if (Array.isArray(detail)) {
    const parts = detail
      .map((item) => {
        if (!isRecord(item) || typeof item.msg !== "string") return null;
        const loc = Array.isArray(item.loc) ? item.loc.slice(1).join(".") : "";
        return loc ? `${loc}: ${item.msg}` : item.msg;
      })
      .filter((part): part is string => part !== null);
    if (parts.length > 0) return parts.join("; ");
  }

  if (typeof error === "string" && error) return error;
  return fallback;
}

export function unexpectedFormatMessage(method: string, path: string, fields: readonly string[]): string {
  const fieldSummary = fields.length ? ` (invalid response fields: ${fields.slice(0, 3).join(", ")})` : "";
  return `The server sent a response in an unexpected format for ${method} ${path}${fieldSummary}`;
}

export function isApiError(error: unknown): error is ApiError {
  return error instanceof ApiError;
}

/** User-facing text for an error, safe to render (plain string, never HTML). */
export function describeError(error: unknown): string {
  if (isApiError(error)) {
    switch (error.kind) {
      case "offline":
        if (error.message && !/\b(connector|offline|bridge)\b/i.test(error.message) && error.message.length > 10) {
          return error.message;
        }
        return "The Tally connector is offline. Start the connector and try again.";
      case "timeout":
        return "The connector did not respond in time. For writes, check the job status before retrying.";
      case "unauthorized":
        return "Your session has expired. Please sign in again.";
      case "payment_required":
        return error.message || "An active subscription is required. Open Billing & Subscription to renew.";
      case "forbidden":
        return "You do not have permission to do this.";
      case "network":
        return "Could not reach the TallyEntry server. Check your connection.";
      default:
        return error.message;
    }
  }
  return error instanceof Error ? error.message : "Something went wrong.";
}
