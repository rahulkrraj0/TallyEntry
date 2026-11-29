"use client";

import type { ReactNode } from "react";

import { ErrorState } from "@/components/feedback/error-state";
import { LogoMark } from "@/components/layout/logo";
import { isApiError } from "@/lib/api/errors";

import { useSession } from "./api";

/**
 * Blocks the app until the session is confirmed by the API. A 401 is handled globally
 * (redirect to /login); any other failure shows an error instead of an empty app.
 */
export function AuthGate({ children }: { children: ReactNode }) {
  const session = useSession();

  if (session.isPending || (session.isError && isApiError(session.error) && session.error.kind === "unauthorized")) {
    return (
      <div className="flex min-h-dvh items-center justify-center" role="status" aria-label="Checking your session">
        <LogoMark className="size-10 animate-pulse" />
      </div>
    );
  }
  if (session.isError) {
    return (
      <div className="mx-auto max-w-md p-8">
        <ErrorState error={session.error} onRetry={() => void session.refetch()} />
      </div>
    );
  }
  return <>{children}</>;
}
