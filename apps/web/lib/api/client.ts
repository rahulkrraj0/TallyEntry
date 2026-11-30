import type { z } from "zod";

import { ApiError, extractMessage, kindFromStatus, unexpectedFormatMessage } from "./errors";
import { shouldAttemptRefresh } from "./refresh";

const API_URL = (process.env.NEXT_PUBLIC_API_URL ?? "").replace(/\/+$/, "");
const API_PREFIX = "/api/v1";

type Method = "GET" | "POST" | "PATCH" | "DELETE";

export interface RequestOptions {
  method?: Method;
  body?: unknown;
  /** TanStack Query passes its AbortSignal here so navigating away cancels the request. */
  signal?: AbortSignal;
}

let unauthorizedHandler: (() => void) | null = null;

/** Register one global reaction to a session that cannot be renewed (e.g. clear caches, go to sign-in). */
export function setUnauthorizedHandler(handler: (() => void) | null): void {
  unauthorizedHandler = handler;
}

async function readBody(response: Response): Promise<unknown> {
  const text = await response.text();
  if (!text) return null;
  try {
    return JSON.parse(text) as unknown;
  } catch {
    return null;
  }
}

const sleep = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms));

async function attemptRefresh(): Promise<boolean> {
  for (let attempt = 0; attempt < 2; attempt += 1) {
    try {
      const response = await fetch(`${API_URL}${API_PREFIX}/auth/refresh`, { method: "POST", credentials: "include" });
      if (response.ok) return true;
      // 409: another tab just rotated the refresh token. Its new cookie is shared, so try once more.
      if (response.status === 409 && attempt === 0) {
        await sleep(400);
        continue;
      }
      return false;
    } catch {
      return false;
    }
  }
  return false;
}

let refreshInFlight: Promise<boolean> | null = null;

/** One refresh at a time per tab, however many requests hit a 401 together. */
function refreshSession(): Promise<boolean> {
  refreshInFlight ??= attemptRefresh().finally(() => {
    refreshInFlight = null;
  });
  return refreshInFlight;
}

async function send(path: string, { method = "GET", body, signal }: RequestOptions): Promise<{ response: Response; data: unknown }> {
  let response: Response;
  try {
    response = await fetch(`${API_URL}${API_PREFIX}${path}`, {
      method,
      credentials: "include",
      signal,
      // FormData (file uploads): the browser must set the multipart Content-Type itself, with its boundary.
      headers: {
        Accept: "application/json",
        ...(body !== undefined && !(body instanceof FormData) ? { "Content-Type": "application/json" } : {}),
      },
      body: body === undefined ? undefined : body instanceof FormData ? body : JSON.stringify(body),
    });
  } catch (error) {
    if (error instanceof DOMException && error.name === "AbortError") {
      throw new ApiError("Request cancelled", 0, "aborted");
    }
    throw new ApiError("Could not reach the TallyEntry server", 0, "network");
  }
  return { response, data: await readBody(response) };
}

async function sendRaw(path: string, signal?: AbortSignal): Promise<Response> {
  try {
    return await fetch(`${API_URL}${API_PREFIX}${path}`, {
      credentials: "include",
      signal,
      headers: { Accept: "application/octet-stream" },
    });
  } catch (error) {
    if (error instanceof DOMException && error.name === "AbortError") {
      throw new ApiError("Request cancelled", 0, "aborted");
    }
    throw new ApiError("Could not reach the TallyEntry server", 0, "network");
  }
}

/**
 * Typed request to the TallyEntry API.
 *
 * - Auth is the API's HttpOnly session cookies (`credentials: "include"`); no token is held in JS.
 * - An expired access token (401) is renewed once with the refresh cookie and the request replayed.
 *   If renewal fails the global unauthorized handler sends the user to sign-in.
 * - The response is validated with `schema`, so a contract mismatch fails loudly instead of rendering bad data.
 * - Errors are always `ApiError` with a `kind` the UI can branch on.
 */
export async function apiRequest<S extends z.ZodTypeAny>(
  path: string,
  schema: S,
  options: RequestOptions = {},
): Promise<z.infer<S>> {
  let { response, data } = await send(path, options);

  if (response.status === 401 && shouldAttemptRefresh(path)) {
    if (await refreshSession()) {
      ({ response, data } = await send(path, options));
    }
    if (response.status === 401) unauthorizedHandler?.();
  }

  if (!response.ok) {
    throw new ApiError(
      extractMessage(data, `Request failed (${response.status})`),
      response.status,
      kindFromStatus(response.status),
      data,
    );
  }

  const parsed = schema.safeParse(data);
  if (!parsed.success) {
    const invalidFields = parsed.error.issues.map((issue) =>
      issue.path.length ? issue.path.map(String).join(".") : "response",
    );
    throw new ApiError(
      unexpectedFormatMessage(options.method ?? "GET", path, invalidFields),
      response.status,
      "unknown",
      data,
    );
  }
  return parsed.data;
}

/** Authenticated download using the same single-flight session refresh as JSON requests. */
export async function apiDownload(path: string, options: Omit<RequestOptions, "body" | "method"> = {}): Promise<Blob> {
  let response = await sendRaw(path, options.signal);

  if (response.status === 401 && shouldAttemptRefresh(path)) {
    if (await refreshSession()) {
      response = await sendRaw(path, options.signal);
    }
    if (response.status === 401) unauthorizedHandler?.();
  }

  if (!response.ok) {
    const data = await readBody(response);
    throw new ApiError(
      extractMessage(data, `Request failed (${response.status})`),
      response.status,
      kindFromStatus(response.status),
      data,
    );
  }

  return response.blob();
}
