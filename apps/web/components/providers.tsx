"use client";

import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { ThemeProvider } from "next-themes";
import { useEffect, useState, type ReactNode } from "react";

import { setUnauthorizedHandler } from "@/lib/api/client";
import { isAuthPath } from "@/lib/auth/validation";
import { NO_MUTATION_RETRY, queryRetryDelay, shouldRetryQuery } from "@/lib/api/retry";

export function Providers({ children }: { children: ReactNode }) {
  const [queryClient] = useState(
    () =>
      new QueryClient({
        defaultOptions: {
          queries: {
            staleTime: 30_000,
            retry: shouldRetryQuery,
            retryDelay: queryRetryDelay,
            refetchOnWindowFocus: false,
          },
          // Writes must never replay automatically: a retry can create a duplicate in Tally.
          mutations: { retry: NO_MUTATION_RETRY },
        },
      }),
  );

  // An expired or revoked session (401) anywhere sends the user to sign-in and drops cached data.
  // Failed sign-in attempts already happen on an auth page, so they do not trigger this.
  useEffect(() => {
    setUnauthorizedHandler(() => {
      const { pathname, search } = window.location;
      if (isAuthPath(pathname)) return;
      queryClient.clear();
      window.location.assign(`/login?next=${encodeURIComponent(pathname + search)}`);
    });
    return () => setUnauthorizedHandler(null);
  }, [queryClient]);

  return (
    <ThemeProvider attribute="class" defaultTheme="light" enableSystem={false} disableTransitionOnChange>
      <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>
    </ThemeProvider>
  );
}
