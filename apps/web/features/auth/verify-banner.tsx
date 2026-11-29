"use client";

import { MailWarning } from "lucide-react";

import { Button } from "@/components/ui/button";

import { useResendVerification, useSession } from "./api";

/** Shown until the user confirms their email. Inviting people and registering connectors need it. */
export function VerifyBanner() {
  const { data } = useSession();
  const resend = useResendVerification();
  if (!data || data.user.email_verified) return null;

  return (
    <div role="status" className="no-print flex flex-wrap items-center gap-3 border-b border-warning/30 bg-warning/10 px-4 py-2 text-sm sm:px-6">
      <MailWarning className="size-4 shrink-0 text-warning" aria-hidden />
      <p className="flex-1 text-foreground">
        Confirm your email address ({data.user.email}) to invite team members and register connectors.
      </p>
      {resend.isSuccess ? (
        <span className="text-xs text-muted-foreground">Verification email sent</span>
      ) : (
        <Button size="sm" variant="outline" disabled={resend.isPending} onClick={() => resend.mutate()}>
          {resend.isPending ? "Sending…" : "Resend verification email"}
        </Button>
      )}
      {resend.isError ? <span className="text-xs text-destructive">Could not send. Try again later.</span> : null}
    </div>
  );
}
