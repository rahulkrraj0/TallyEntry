"use client";

import { zodResolver } from "@hookform/resolvers/zod";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { useState } from "react";
import { useForm } from "react-hook-form";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { loginSchema, recoveryCodeSchema, safeNextPath, totpCodeSchema, type LoginValues } from "@/lib/auth/validation";

import { useLogin, useMfaVerify } from "./api";
import { AuthCard } from "./auth-card";
import { FormError } from "./form-error";
import { FormField } from "./form-field";

function SecondFactor({ mfaToken, onDone, onBack }: { mfaToken: string; onDone: () => void; onBack: () => void }) {
  const verify = useMfaVerify();
  const [useRecovery, setUseRecovery] = useState(false);
  const [value, setValue] = useState("");
  const [problem, setProblem] = useState<string | null>(null);

  function submit(event: React.FormEvent) {
    event.preventDefault();
    const parsed = (useRecovery ? recoveryCodeSchema : totpCodeSchema).safeParse(value);
    if (!parsed.success) {
      setProblem(parsed.error.issues[0]?.message ?? "Enter a valid code");
      return;
    }
    setProblem(null);
    verify.mutate(
      useRecovery ? { mfa_token: mfaToken, recovery_code: parsed.data } : { mfa_token: mfaToken, code: parsed.data },
      { onSuccess: onDone },
    );
  }

  return (
    <AuthCard
      title="Two-step verification"
      description={useRecovery ? "Enter one of your recovery codes." : "Enter the 6-digit code from your authenticator app."}
      footer={
        <button type="button" onClick={onBack} className="font-medium text-primary hover:underline">
          Back to sign in
        </button>
      }
    >
      <form noValidate className="space-y-4" onSubmit={submit}>
        <FormField id="code" label={useRecovery ? "Recovery code" : "Authentication code"} error={problem ?? undefined}>
          <Input
            id="code"
            value={value}
            onChange={(e) => setValue(e.target.value)}
            inputMode={useRecovery ? "text" : "numeric"}
            autoComplete="one-time-code"
            autoFocus
            aria-invalid={!!problem}
          />
        </FormField>
        <FormError error={verify.error} />
        <Button type="submit" className="w-full" disabled={verify.isPending}>
          {verify.isPending ? "Verifying…" : "Verify"}
        </Button>
        <button
          type="button"
          className="w-full text-center text-xs font-medium text-primary hover:underline"
          onClick={() => {
            setUseRecovery((v) => !v);
            setValue("");
            setProblem(null);
          }}
        >
          {useRecovery ? "Use an authenticator code instead" : "Use a recovery code"}
        </button>
      </form>
    </AuthCard>
  );
}

export function LoginForm() {
  const next = safeNextPath(useSearchParams().get("next"));
  const login = useLogin();
  const [mfaToken, setMfaToken] = useState<string | null>(null);
  const {
    register,
    handleSubmit,
    formState: { errors },
  } = useForm<LoginValues>({ resolver: zodResolver(loginSchema) });

  if (mfaToken) {
    return <SecondFactor mfaToken={mfaToken} onDone={() => window.location.replace(next)} onBack={() => setMfaToken(null)} />;
  }

  return (
    <AuthCard
      title="Sign in to TallyEntry"
      description="Use the account you registered with."
      footer={
        <>
          New to TallyEntry?{" "}
          <Link href="/register" className="font-medium text-primary hover:underline">
            Create an account
          </Link>
        </>
      }
    >
      <form
        noValidate
        className="space-y-4"
        onSubmit={handleSubmit((values) =>
          login.mutate(values, {
            onSuccess: (result) => (result.mfa_required ? setMfaToken(result.mfa_token) : window.location.replace(next)),
          }),
        )}
      >
        <FormField id="email" label="Email" error={errors.email?.message}>
          <Input id="email" type="email" autoComplete="email" autoFocus aria-invalid={!!errors.email} {...register("email")} />
        </FormField>
        <FormField id="password" label="Password" error={errors.password?.message}>
          <Input id="password" type="password" autoComplete="current-password" aria-invalid={!!errors.password} {...register("password")} />
        </FormField>
        <div className="flex justify-end">
          <Link href="/forgot-password" className="text-xs font-medium text-primary hover:underline">
            Forgot password?
          </Link>
        </div>
        <FormError error={login.error} showApiMessage />
        <Button type="submit" className="w-full" disabled={login.isPending}>
          {login.isPending ? "Signing in…" : "Sign in"}
        </Button>
      </form>
    </AuthCard>
  );
}
