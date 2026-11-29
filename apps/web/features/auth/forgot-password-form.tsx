"use client";

import { zodResolver } from "@hookform/resolvers/zod";
import Link from "next/link";
import { useForm } from "react-hook-form";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { forgotPasswordSchema, type ForgotPasswordValues } from "@/lib/auth/validation";

import { useForgotPassword } from "./api";
import { AuthCard } from "./auth-card";
import { FormError } from "./form-error";
import { FormField } from "./form-field";

export function ForgotPasswordForm() {
  const forgot = useForgotPassword();
  const {
    register,
    handleSubmit,
    formState: { errors },
  } = useForm<ForgotPasswordValues>({ resolver: zodResolver(forgotPasswordSchema) });

  const back = (
    <Link href="/login" className="font-medium text-primary hover:underline">
      Back to sign in
    </Link>
  );

  if (forgot.isSuccess) {
    return (
      <AuthCard title="Check your email" footer={back}>
        <p role="status" className="text-sm text-muted-foreground">
          If an account exists for that email, we have sent a link to reset your password. The link expires in 30 minutes.
        </p>
      </AuthCard>
    );
  }

  return (
    <AuthCard title="Reset your password" description="Enter your email and we will send you a reset link." footer={back}>
      <form noValidate className="space-y-4" onSubmit={handleSubmit((values) => forgot.mutate(values))}>
        <FormField id="email" label="Email" error={errors.email?.message}>
          <Input id="email" type="email" autoComplete="email" autoFocus aria-invalid={!!errors.email} {...register("email")} />
        </FormField>
        <FormError error={forgot.error} />
        <Button type="submit" className="w-full" disabled={forgot.isPending}>
          {forgot.isPending ? "Sending…" : "Send reset link"}
        </Button>
      </form>
    </AuthCard>
  );
}
