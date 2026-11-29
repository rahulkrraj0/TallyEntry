"use client";

import { QRCodeSVG } from "qrcode.react";
import { useState } from "react";

import { PageHeader } from "@/components/layout/page-header";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { recoveryCodeSchema, totpCodeSchema } from "@/lib/auth/validation";

import { useMfaDisable, useMfaEnable, useMfaSetup, useSession } from "./api";
import { FormError } from "./form-error";
import { FormField } from "./form-field";

function RecoveryCodes({ codes, onDone }: { codes: string[]; onDone: () => void }) {
  return (
    <div className="space-y-3">
      <p className="text-sm">
        Two-step verification is on. Save these recovery codes now. Each works once if you lose your phone, and they will not be shown again.
      </p>
      <ul className="num grid grid-cols-2 gap-2 rounded-md border bg-muted/40 p-3 font-mono text-sm">
        {codes.map((c) => (
          <li key={c}>{c}</li>
        ))}
      </ul>
      <div className="flex gap-2">
        <Button variant="outline" onClick={() => void navigator.clipboard?.writeText(codes.join("\n"))}>
          Copy codes
        </Button>
        <Button onClick={onDone}>I have saved them</Button>
      </div>
    </div>
  );
}

function Enroll({ onCancel }: { onCancel: () => void }) {
  const setup = useMfaSetup();
  const enable = useMfaEnable();
  const [code, setCode] = useState("");
  const [problem, setProblem] = useState<string | null>(null);
  const [codes, setCodes] = useState<string[] | null>(null);

  if (codes) return <RecoveryCodes codes={codes} onDone={onCancel} />;

  if (!setup.data) {
    return (
      <div className="space-y-3">
        <FormError error={setup.error} />
        <div className="flex gap-2">
          <Button onClick={() => setup.mutate()} disabled={setup.isPending}>
            {setup.isPending ? "Preparing…" : "Start setup"}
          </Button>
          <Button variant="outline" onClick={onCancel}>
            Cancel
          </Button>
        </div>
      </div>
    );
  }

  return (
    <form
      noValidate
      className="space-y-4"
      onSubmit={(e) => {
        e.preventDefault();
        const parsed = totpCodeSchema.safeParse(code);
        if (!parsed.success) return setProblem(parsed.error.issues[0]?.message ?? "Enter the 6-digit code");
        setProblem(null);
        enable.mutate(parsed.data, { onSuccess: (r) => setCodes(r.recovery_codes) });
      }}
    >
      <p className="text-sm">Scan this with an authenticator app (Google Authenticator, Microsoft Authenticator, 1Password, Authy), then enter the 6-digit code it shows.</p>
      <div className="inline-block rounded-md border bg-white p-3">
        <QRCodeSVG value={setup.data.otpauth_uri} size={168} />
      </div>
      <p className="text-xs text-muted-foreground">
        Cannot scan? Enter this key manually: <span className="num select-all font-mono text-foreground">{setup.data.secret}</span>
      </p>
      <FormField id="mfa-code" label="Code from the app" error={problem ?? undefined}>
        <Input id="mfa-code" value={code} onChange={(e) => setCode(e.target.value)} inputMode="numeric" autoComplete="one-time-code" autoFocus className="max-w-40" />
      </FormField>
      <FormError error={enable.error} />
      <div className="flex gap-2">
        <Button type="submit" disabled={enable.isPending}>
          {enable.isPending ? "Checking…" : "Turn on"}
        </Button>
        <Button variant="outline" onClick={onCancel}>
          Cancel
        </Button>
      </div>
    </form>
  );
}

function Disable({ onCancel }: { onCancel: () => void }) {
  const disable = useMfaDisable();
  const [password, setPassword] = useState("");
  const [value, setValue] = useState("");
  const [recovery, setRecovery] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);

  return (
    <form
      noValidate
      className="space-y-4"
      onSubmit={(e) => {
        e.preventDefault();
        const parsed = (recovery ? recoveryCodeSchema : totpCodeSchema).safeParse(value);
        if (!password) return setProblem("Enter your password");
        if (!parsed.success) return setProblem(parsed.error.issues[0]?.message ?? "Enter a valid code");
        setProblem(null);
        disable.mutate(recovery ? { password, recovery_code: parsed.data } : { password, code: parsed.data }, { onSuccess: onCancel });
      }}
    >
      <p className="text-sm">To turn off two-step verification, confirm your password and a current code.</p>
      <FormField id="mfa-pw" label="Password">
        <Input id="mfa-pw" type="password" autoComplete="current-password" value={password} onChange={(e) => setPassword(e.target.value)} />
      </FormField>
      <FormField id="mfa-off-code" label={recovery ? "Recovery code" : "Authentication code"} error={problem ?? undefined}>
        <Input id="mfa-off-code" value={value} onChange={(e) => setValue(e.target.value)} autoComplete="one-time-code" />
      </FormField>
      <button type="button" className="text-xs font-medium text-primary hover:underline" onClick={() => setRecovery((v) => !v)}>
        {recovery ? "Use an authenticator code" : "Use a recovery code"}
      </button>
      <FormError error={disable.error} />
      <div className="flex gap-2">
        <Button type="submit" variant="destructive" disabled={disable.isPending}>
          {disable.isPending ? "Turning off…" : "Turn off"}
        </Button>
        <Button variant="outline" onClick={onCancel}>
          Cancel
        </Button>
      </div>
    </form>
  );
}

export function SecurityView() {
  const { data } = useSession();
  const [mode, setMode] = useState<"idle" | "enroll" | "disable">("idle");
  const enabled = data?.user.mfa_enabled ?? false;

  return (
    <>
      <PageHeader title="Security" description="Protect your account and the accounting data it can reach." />
      <Card className="max-w-2xl">
        <CardHeader>
          <div className="flex items-center justify-between gap-3">
            <CardTitle>Two-step verification</CardTitle>
            <Badge variant={enabled ? "success" : "neutral"}>{enabled ? "On" : "Off"}</Badge>
          </div>
          <CardDescription>Ask for a code from an authenticator app each time you sign in.</CardDescription>
        </CardHeader>
        <CardContent>
          {mode === "enroll" ? (
            <Enroll onCancel={() => setMode("idle")} />
          ) : mode === "disable" ? (
            <Disable onCancel={() => setMode("idle")} />
          ) : enabled ? (
            <Button variant="outline" onClick={() => setMode("disable")}>
              Turn off
            </Button>
          ) : (
            <Button onClick={() => setMode("enroll")}>Set up two-step verification</Button>
          )}
        </CardContent>
      </Card>
    </>
  );
}
