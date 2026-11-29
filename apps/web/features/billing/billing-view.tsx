"use client";

import { zodResolver } from "@hookform/resolvers/zod";
import { Copy, ExternalLink, ShieldCheck } from "lucide-react";
import Link from "next/link";
import { QRCodeSVG } from "qrcode.react";
import { useEffect, useState } from "react";
import { useForm } from "react-hook-form";
import { z } from "zod";

import { ErrorState } from "@/components/feedback/error-state";
import { PageHeader } from "@/components/layout/page-header";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import { FormError } from "@/features/auth/form-error";
import { FormField } from "@/features/auth/form-field";
import { useSession } from "@/features/auth/api";
import { useBilling, useSubmitPayment, useUpdatePayoutDetails } from "./api";
import { SUBSCRIPTION_UPI_ID, SUBSCRIPTION_UPI_URI } from "./upi-payment";

const paymentSchema = z.object({
  payment_reference: z.string().trim().min(6, "Enter the UPI transaction reference").max(128),
});
type PaymentValues = z.infer<typeof paymentSchema>;

function date(value: string | null): string {
  if (!value) return "Not activated";
  return new Intl.DateTimeFormat(undefined, { dateStyle: "medium" }).format(new Date(value));
}

export function BillingView() {
  const session = useSession();
  const billing = useBilling();
  const submit = useSubmitPayment();
  const payout = useUpdatePayoutDetails();
  const [payoutPhone, setPayoutPhone] = useState("");
  useEffect(() => {
    if (!billing.data) return;
    setPayoutPhone((current) => current || billing.data.payout_contact_phone || "");
  }, [billing.data]);
  const [payoutUpi, setPayoutUpi] = useState("");
  const [copied, setCopied] = useState(false);
  const owner = session.data?.organization.role === "owner";
  const form = useForm<PaymentValues>({ resolver: zodResolver(paymentSchema) });

  useEffect(() => {
    if (!billing.data) return;
    setPayoutUpi((current) => current || billing.data.payout_upi_id || "");
  }, [billing.data]);

  if (billing.isPending) return <Skeleton className="h-64" />;
  if (billing.isError) return <ErrorState error={billing.error} onRetry={() => void billing.refetch()} />;
  const current = billing.data;
  const statusLabel = current.status === "trial_pending"
    ? "Trial available"
    : current.status === "trial"
      ? "Trial active"
      : current.status;

  async function copyReferral() {
    if (!current.referral_code) return;
    await navigator.clipboard.writeText(current.referral_code);
    setCopied(true);
    window.setTimeout(() => setCopied(false), 2000);
  }

  return (
    <>
      <PageHeader title="Billing & Subscription" description="Your free trial, subscription payments, and referral rewards." />
      <div className="space-y-5">
        <Card>
          <CardHeader>
            <CardTitle>Subscription status</CardTitle>
            <CardDescription>Activate the Bridge to start your {current.trial_days}-day free trial. Trials are limited to one per Bridge device. Paid subscriptions cost ₹1,100 for 28 days and are activated after administrator review.</CardDescription>
          </CardHeader>
          <CardContent className="space-y-3">
            <div className="flex flex-wrap items-center gap-3">
              <Badge variant={current.status === "active" || current.status === "trial" ? "success" : current.status === "legacy" ? "neutral" : "warning"}>{statusLabel}</Badge>
              <span className="text-sm">Valid until: <strong>{date(current.expires_at)}</strong></span>
            </div>
            {current.status === "trial" ? (
              <p className="text-sm text-muted-foreground">Your free trial is active. It ends on {date(current.expires_at)}; subscribe to keep using features that require a subscription.</p>
            ) : null}
            {current.status === "trial_pending" ? (
              <p className="text-sm text-muted-foreground">Activate a Bridge to start your free trial.</p>
            ) : null}
            {current.status === "pending" && !current.starts_at ? (
              <p className="text-sm text-muted-foreground">A free trial is not available for this Bridge. Submit a payment reference to request a paid subscription.</p>
            ) : null}
            {current.status === "expired" ? (
              <p className="text-sm text-muted-foreground">Your trial or subscription has ended. Submit a payment reference to request a paid subscription.</p>
            ) : null}
            {current.status === "legacy" ? (
              <p className="text-sm text-muted-foreground">This organization existed before subscriptions were introduced. File uploads require an active, unexpired subscription.</p>
            ) : null}
          </CardContent>
        </Card>

        <div className="space-y-5">
          <Card className="mx-auto max-w-xl">
            <CardHeader>
              <CardTitle>Subscription payment</CardTitle>
              <CardDescription>Scan the QR to prefill the payee and ₹1,100 amount in your UPI app.</CardDescription>
            </CardHeader>
            <CardContent className="space-y-4">
              <div className="flex justify-center rounded-lg border bg-white p-5">
                <QRCodeSVG
                  value={SUBSCRIPTION_UPI_URI}
                  size={320}
                  level="M"
                  title="UPI payment QR for ₹1,100"
                  className="h-72 w-72 max-w-full sm:h-80 sm:w-80"
                />
              </div>
              <p className="text-center text-sm"><strong>UPI ID:</strong> <code className="rounded bg-muted px-2 py-1">{SUBSCRIPTION_UPI_ID}</code></p>
              <p className="text-xs text-muted-foreground">Amount: ₹1,100 (prefilled in the QR). After payment, submit the UPI UTR/reference number below. Payment remains pending until an administrator verifies it.</p>
              {owner ? (
                <form className="space-y-3 border-t pt-3" onSubmit={form.handleSubmit((values) => submit.mutate(values.payment_reference, { onSuccess: () => form.reset() }))}>
                  <FormField id="payment_reference" label="UPI transaction reference / UTR" error={form.formState.errors.payment_reference?.message} hint="Enter the UTR shown by your UPI app after payment.">
                    <Input id="payment_reference" autoComplete="off" {...form.register("payment_reference")} />
                  </FormField>
                  <FormError error={submit.error} />
                  {submit.isSuccess ? <p role="status" className="text-sm text-success">Payment reference submitted for verification. Activation is pending administrator approval.</p> : null}
                  <Button type="submit" disabled={submit.isPending}>{submit.isPending ? "Submitting…" : "Submit payment reference"}</Button>
                </form>
              ) : (
                <p className="text-sm text-muted-foreground">Ask your organization owner to manage subscription payments.</p>
              )}
            </CardContent>
          </Card>

          <Card>
            <CardHeader>
              <CardTitle>Referral program</CardTitle>
              <CardDescription>Share your organization code. Earn ₹100 for each renewal paid by an organization referred using your code.</CardDescription>
            </CardHeader>
            <CardContent className="space-y-3">
              {owner && current.referral_code ? (
                <>
                  <div className="flex flex-wrap items-center gap-2">
                    <code className="rounded border bg-muted px-3 py-2 font-mono text-sm">{current.referral_code}</code>
                    <Button type="button" variant="outline" size="sm" onClick={() => void copyReferral()}><Copy /> {copied ? "Copied" : "Copy code"}</Button>
                  </div>
                  <p className="text-sm">Available payout balance: <strong>₹{(current.referral_balance_paise / 100).toFixed(2)}</strong></p>
                  <p className="text-sm">Total referral earned: <strong>₹{(current.referral_earned_paise / 100).toFixed(2)}</strong></p>
                  <div className="grid gap-2 border-t pt-3">
                    <label className="grid gap-1 text-sm">Your payout UPI ID
                      <Input value={payoutUpi} onChange={(event) => setPayoutUpi(event.target.value)} placeholder="name@bank" autoComplete="off" />
                    </label>
                    <label className="grid gap-1 text-sm">Payout contact number
                      <Input value={payoutPhone} onChange={(event) => setPayoutPhone(event.target.value)} placeholder="+91 9876543210" type="tel" autoComplete="tel" />
                    </label>
                    <FormError error={payout.error} />
                    {payout.isSuccess ? <p role="status" className="text-xs text-success">Payout details saved.</p> : null}
                    <Button
                      type="button"
                      size="sm"
                      variant="outline"
                      disabled={
                        payout.isPending ||
                        !/^[A-Za-z0-9._-]{2,}@[A-Za-z0-9.-]{2,}$/.test(payoutUpi.trim()) ||
                        payoutPhone.replace(/\D/g, "").length < 10
                      }
                      onClick={() => payout.mutate({ payout_upi_id: payoutUpi.trim(), payout_contact_phone: payoutPhone.trim() })}
                    >
                      {payout.isPending ? "Saving…" : "Save payout details"}
                    </Button>
                  </div>
                  <p className="text-xs text-muted-foreground">Rewards are credited after the referred organization&apos;s renewal is manually verified and approved. The first activation does not earn a renewal reward. Reward payout is handled manually by the administrator.</p>
                </>
              ) : (
                <p className="text-sm text-muted-foreground">The organization owner can see and share the referral code.</p>
              )}
              <p className="flex items-start gap-2 text-xs text-muted-foreground"><ShieldCheck className="size-4 shrink-0" /> Only an administrator&apos;s verified approval activates a subscription or records a referral reward.</p>
            </CardContent>
          </Card>
        </div>

        <Card>
          <CardHeader>
            <CardTitle>Payment submissions</CardTitle>
            <CardDescription>Recent payment references submitted for administrator verification.</CardDescription>
          </CardHeader>
          <CardContent>
            {current.payments.length ? (
              <ul className="divide-y">
                {current.payments.map((payment) => (
                  <li key={payment.id} className="flex flex-wrap items-center justify-between gap-2 py-3 first:pt-0 last:pb-0">
                    <div className="text-sm">
                      <p className="font-medium">Reference {payment.payment_reference}</p>
                      <p className="text-xs text-muted-foreground">Submitted {date(payment.submitted_at)} · ₹{(payment.amount_paise / 100).toFixed(2)}{payment.decision_note ? ` · ${payment.decision_note}` : ""}</p>
                    </div>
                    <Badge variant={payment.status === "approved" ? "success" : payment.status === "rejected" ? "destructive" : "warning"}>{payment.status}</Badge>
                  </li>
                ))}
              </ul>
            ) : <p className="text-sm text-muted-foreground">No payment references submitted.</p>}
          </CardContent>
        </Card>

        {session.data?.user.is_platform_admin ? (
          <Button asChild variant="outline"><Link href="/platform-admin"><ExternalLink /> Open platform administration</Link></Button>
        ) : null}
      </div>
    </>
  );
}
