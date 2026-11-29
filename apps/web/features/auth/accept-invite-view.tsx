"use client";

import { zodResolver } from "@hookform/resolvers/zod";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useForm } from "react-hook-form";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { acceptInviteSchema, type AcceptInviteValues } from "@/lib/auth/validation";

import { useAcceptInviteExisting, useAcceptInviteNew, useInvitePreview, useSession } from "./api";
import { AuthCard } from "./auth-card";
import { FormError } from "./form-error";
import { FormField } from "./form-field";

export function AcceptInviteView({ token }: { token: string | null }) {
  const router = useRouter();
  const preview = useInvitePreview(token);
  const session = useSession();
  const acceptNew = useAcceptInviteNew();
  const acceptExisting = useAcceptInviteExisting();
  const {
    register,
    handleSubmit,
    formState: { errors },
  } = useForm<AcceptInviteValues>({ resolver: zodResolver(acceptInviteSchema) });

  if (!token || preview.isError) {
    return (
      <AuthCard title="Invitation not available">
        <p className="text-sm text-muted-foreground">
          This invitation link is invalid, already used or has expired. Ask the person who invited you to send a new one.
        </p>
        <Button asChild variant="outline" className="w-full">
          <Link href="/login">Go to sign in</Link>
        </Button>
      </AuthCard>
    );
  }
  if (preview.isPending) {
    return (
      <AuthCard title="Loading invitation">
        <p role="status" className="text-sm text-muted-foreground">
          One moment…
        </p>
      </AuthCard>
    );
  }

  const invite = preview.data;
  const heading = `Join ${invite.organization_name}`;
  const description = `You were invited as ${invite.role} (${invite.email}).`;

  if (invite.account_exists) {
    const signedInAsInvitee = session.data?.user.email === invite.email;
    return (
      <AuthCard title={heading} description={description}>
        {signedInAsInvitee ? (
          <>
            <FormError error={acceptExisting.error} />
            <Button
              className="w-full"
              disabled={acceptExisting.isPending}
              onClick={() => acceptExisting.mutate(token, { onSuccess: () => router.replace("/dashboard") })}
            >
              {acceptExisting.isPending ? "Joining…" : "Accept invitation"}
            </Button>
          </>
        ) : (
          <>
            <p className="text-sm text-muted-foreground">
              An account already exists for {invite.email}. Sign in with it, then open this invitation link again.
              {session.data ? ` You are currently signed in as ${session.data.user.email}.` : ""}
            </p>
            <Button asChild className="w-full">
              <Link href={`/login?next=${encodeURIComponent(`/accept-invite?token=${token}`)}`}>Sign in</Link>
            </Button>
          </>
        )}
      </AuthCard>
    );
  }

  return (
    <AuthCard title={heading} description={`${description} Create your account to accept.`}>
      <form
        noValidate
        className="space-y-4"
        onSubmit={handleSubmit((v) =>
          acceptNew.mutate(
            { token, full_name: v.full_name, password: v.password },
            { onSuccess: () => router.replace("/dashboard") },
          ),
        )}
      >
        <FormField id="full_name" label="Your name" error={errors.full_name?.message}>
          <Input id="full_name" autoComplete="name" autoFocus aria-invalid={!!errors.full_name} {...register("full_name")} />
        </FormField>
        <FormField id="password" label="Password" error={errors.password?.message} hint="At least 10 characters with upper and lower case letters and a number.">
          <Input id="password" type="password" autoComplete="new-password" aria-invalid={!!errors.password} {...register("password")} />
        </FormField>
        <FormField id="confirm_password" label="Confirm password" error={errors.confirm_password?.message}>
          <Input id="confirm_password" type="password" autoComplete="new-password" aria-invalid={!!errors.confirm_password} {...register("confirm_password")} />
        </FormField>
        <FormError error={acceptNew.error} />
        <Button type="submit" className="w-full" disabled={acceptNew.isPending}>
          {acceptNew.isPending ? "Creating account…" : "Create account and join"}
        </Button>
      </form>
    </AuthCard>
  );
}
