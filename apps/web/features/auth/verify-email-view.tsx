"use client";

import Link from "next/link";
import { useEffect, useRef } from "react";

import { Button } from "@/components/ui/button";

import { useVerifyEmail } from "./api";
import { AuthCard } from "./auth-card";
import { FormError } from "./form-error";

export function VerifyEmailView({ token }: { token: string | null }) {
  const verify = useVerifyEmail();
  const started = useRef(false);

  useEffect(() => {
    // Once only (React strict mode runs effects twice); the token is single use.
    if (token && !started.current) {
      started.current = true;
      verify.mutate(token);
    }
  }, [token, verify]);

  if (!token) {
    return (
      <AuthCard title="Verification link is missing">
        <p className="text-sm text-muted-foreground">Open the full link from your email, or request a new one from inside TallyEntry.</p>
        <Button asChild className="w-full">
          <Link href="/dashboard">Go to TallyEntry</Link>
        </Button>
      </AuthCard>
    );
  }

  return (
    <AuthCard title={verify.isSuccess ? "Email verified" : "Verifying your email"}>
      {verify.isPending || verify.isIdle ? (
        <p role="status" className="text-sm text-muted-foreground">
          One moment…
        </p>
      ) : null}
      {verify.isSuccess ? (
        <>
          <p role="status" className="text-sm text-muted-foreground">
            Thanks. Your email address is confirmed.
          </p>
          <Button asChild className="w-full">
            <Link href="/dashboard">Continue to TallyEntry</Link>
          </Button>
        </>
      ) : null}
      {verify.isError ? (
        <>
          <FormError error={verify.error} />
          <p className="text-sm text-muted-foreground">Sign in and use “Resend verification email” to get a new link.</p>
          <Button asChild variant="outline" className="w-full">
            <Link href="/login">Sign in</Link>
          </Button>
        </>
      ) : null}
    </AuthCard>
  );
}
