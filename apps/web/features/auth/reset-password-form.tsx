"use client";

import { zodResolver } from "@hookform/resolvers/zod";
import Link from "next/link";
import { useForm } from "react-hook-form";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { resetPasswordSchema, type ResetPasswordValues } from "@/lib/auth/validation";

import { useResetPassword } from "./api";
import { AuthCard } from "./auth-card";
import { FormError } from "./form-error";
import { FormField } from "./form-field";

export function ResetPasswordForm({ token }: { token: string | null }) {
  const reset = useResetPassword();
  const {
    register,
    handleSubmit,
    formState: { errors },
  } = useForm<ResetPasswordValues>({ resolver: zodResolver(resetPasswordSchema) });

  if (!token) {
    return (
      <AuthCard
        title="Reset link is missing"
        footer={
          <Link href="/forgot-password" className="font-medium text-primary hover:underline">
            Request a new link
          </Link>
        }
      >
        <p className="text-sm text-muted-foreground">Open the full link from your email, or request a new one.</p>
      </AuthCard>
    );
  }

  if (reset.isSuccess) {
    return (
      <AuthCard title="Password updated">
        <p role="status" className="text-sm text-muted-foreground">
          Your password has been changed and other sessions were signed out.
        </p>
        <Button asChild className="w-full">
          <Link href="/login">Sign in</Link>
        </Button>
      </AuthCard>
    );
  }

  return (
    <AuthCard title="Choose a new password">
      <form noValidate className="space-y-4" onSubmit={handleSubmit(({ password }) => reset.mutate({ token, password }))}>
        <FormField id="password" label="New password" error={errors.password?.message} hint="At least 10 characters with upper and lower case letters and a number.">
          <Input id="password" type="password" autoComplete="new-password" autoFocus aria-invalid={!!errors.password} {...register("password")} />
        </FormField>
        <FormField id="confirm_password" label="Confirm new password" error={errors.confirm_password?.message}>
          <Input id="confirm_password" type="password" autoComplete="new-password" aria-invalid={!!errors.confirm_password} {...register("confirm_password")} />
        </FormField>
        <FormError error={reset.error} />
        <Button type="submit" className="w-full" disabled={reset.isPending}>
          {reset.isPending ? "Updating…" : "Update password"}
        </Button>
      </form>
    </AuthCard>
  );
}
