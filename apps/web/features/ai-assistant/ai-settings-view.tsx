"use client";

import { ArrowDown, ArrowUp, CheckCircle2, KeyRound, Plus, RefreshCw, Trash2, Wallet } from "lucide-react";
import { QRCodeSVG } from "qrcode.react";
import { useState } from "react";

import { PageHeader } from "@/components/layout/page-header";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { DEFAULT_PAGE_SIZE, Pagination, paginateRows } from "@/components/ui/pagination";
import { FormError } from "@/features/auth/form-error";
import { describeError } from "@/lib/api/errors";

import {
  useAiRechargePacks,
  useAiTransactions,
  useAiWallet,
  useClaimStarterCredits,
  useCreateOrgAiKey,
  useDeleteOrgAiKey,
  useMyAiRecharges,
  useOrgAiKeys,
  useReorderOrgAiKeys,
  useResetOrgAiKey,
  useSubmitAiRecharge,
  useTestOrgAiKey,
  useUpdateAiWallet,
  useUpdateOrgAiKey,
  type AIKey,
} from "./api";

function statusBadgeVariant(status: string): "success" | "warning" | "destructive" | "neutral" {
  if (status === "active" || status === "approved") return "success";
  if (status === "rate_limited" || status === "pending") return "warning";
  if (status === "exhausted" || status === "invalid" || status === "rejected") return "destructive";
  return "neutral";
}

function formatInr(paise: number): string {
  return `₹${(paise / 100).toFixed(paise % 100 === 0 ? 0 : 2)}`;
}

export function AiSettingsView() {
  const wallet = useAiWallet();
  const updateWallet = useUpdateAiWallet();
  const claimStarter = useClaimStarterCredits();
  const txs = useAiTransactions();
  const packs = useAiRechargePacks();
  const recharges = useMyAiRecharges();
  const submitRecharge = useSubmitAiRecharge();

  const keys = useOrgAiKeys();
  const createKey = useCreateOrgAiKey();
  const updateKey = useUpdateOrgAiKey();
  const deleteKey = useDeleteOrgAiKey();
  const reorderKeys = useReorderOrgAiKeys();
  const testKey = useTestOrgAiKey();
  const resetKey = useResetOrgAiKey();

  const [label, setLabel] = useState("");
  const [provider, setProvider] = useState<"openrouter" | "openai_compatible">("openrouter");
  const [baseUrl, setBaseUrl] = useState("https://openrouter.ai/api/v1");
  const [apiKey, setApiKey] = useState("");
  const [textModel, setTextModel] = useState("");
  const [visionModel, setVisionModel] = useState("");
  const [keyMessage, setKeyMessage] = useState<string | null>(null);

  const [selectedPackId, setSelectedPackId] = useState("");
  const [utr, setUtr] = useState("");
  const [rechargeSuccess, setRechargeSuccess] = useState<string | null>(null);
  const [txPage, setTxPage] = useState(1);

  const keyList = keys.data ?? [];
  const pagedTxs = paginateRows(txs.data ?? [], txPage, DEFAULT_PAGE_SIZE);
  const activePack = (packs.data ?? []).find((p) => p.id === selectedPackId) ?? packs.data?.[0];
  const upiId = wallet.data?.upi_id || "";
  const upiUri =
    upiId && activePack
      ? `upi://pay?${new URLSearchParams({
          pa: upiId,
          cu: "INR",
          am: (activePack.amount_paise / 100).toFixed(2),
          tn: `TallyEntry AI ${activePack.name}`,
        }).toString()}`
      : "";

  function moveKey(index: number, direction: -1 | 1) {
    const next = [...keyList];
    const target = index + direction;
    if (target < 0 || target >= next.length) return;
    const item = next[index];
    const other = next[target];
    if (!item || !other) return;
    next[index] = other;
    next[target] = item;
    reorderKeys.mutate(next.map((k) => k.id));
  }

  function handleAddKey(event: React.FormEvent) {
    event.preventDefault();
    setKeyMessage(null);
    createKey.mutate(
      {
        label: label.trim(),
        provider,
        base_url: baseUrl.trim(),
        api_key: apiKey.trim(),
        text_model: textModel.trim(),
        vision_model: visionModel.trim(),
      },
      {
        onSuccess: () => {
          setLabel("");
          setApiKey("");
          setTextModel("");
          setVisionModel("");
          setKeyMessage("API key added to your fallback chain.");
        },
      },
    );
  }

  function handleSubmitRecharge(event: React.FormEvent) {
    event.preventDefault();
    if (!activePack) return;
    setRechargeSuccess(null);
    submitRecharge.mutate(
      { pack_id: activePack.id, payment_reference: utr.trim() },
      {
        onSuccess: () => {
          setUtr("");
          setRechargeSuccess("Recharge request submitted. Admin will verify your UPI payment and credit your wallet.");
        },
      },
    );
  }

  return (
    <div className="space-y-6">
      <PageHeader
        title="AI & Credits"
        description="Manage your OpenRouter fallback API keys, prepaid AI credits wallet, free starter tokens, and recharge requests."
      />

      {/* Prepaid Wallet Card */}
      <Card>
        <CardHeader>
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <CardTitle className="flex items-center gap-2">
                <Wallet className="size-4 text-primary" /> Prepaid AI Credit Wallet
              </CardTitle>
              <CardDescription>
                Used only when calling TallyEntry&apos;s platform AI keys. Your own BYOK keys always cost 0 credits.
              </CardDescription>
            </div>
            {wallet.data?.is_low_balance ? <Badge variant="warning">Low balance</Badge> : null}
          </div>
        </CardHeader>
        <CardContent className="space-y-4">
          {wallet.isError ? <FormError error={wallet.error} /> : null}
          {wallet.data ? (
            <>
              <div className="grid gap-3 sm:grid-cols-4">
                <div className="rounded-md border p-3">
                  <p className="text-xs text-muted-foreground">Available balance</p>
                  <p className="text-2xl font-semibold">{wallet.data.balance_credits.toLocaleString()}</p>
                  <p className="text-xs text-muted-foreground">≈ ₹{wallet.data.balance_inr.toFixed(2)} ({wallet.data.credits_per_inr} cr = ₹1)</p>
                </div>
                <div className="rounded-md border p-3">
                  <p className="text-xs text-muted-foreground">Total recharged</p>
                  <p className="text-lg font-semibold">{wallet.data.lifetime_recharged_credits.toLocaleString()}</p>
                </div>
                <div className="rounded-md border p-3">
                  <p className="text-xs text-muted-foreground">Total used</p>
                  <p className="text-lg font-semibold">{wallet.data.lifetime_used_credits.toLocaleString()}</p>
                </div>
                <div className="rounded-md border p-3">
                  <p className="text-xs text-muted-foreground">Platform fallback</p>
                  <p className="text-sm font-medium">{wallet.data.platform_available ? "Available" : "Not configured"}</p>
                  <p className="text-xs text-muted-foreground">Default: {wallet.data.default_text_model}</p>
                </div>
              </div>

              {!wallet.data.free_grant_claimed && wallet.data.free_starter_credits > 0 ? (
                <div className="flex flex-wrap items-center justify-between gap-3 rounded-md border border-primary/30 bg-primary/5 p-3">
                  <div>
                    <p className="text-sm font-medium">
                      Claim {wallet.data.free_starter_credits.toLocaleString()} free starter AI credits
                    </p>
                    <p className="text-xs text-muted-foreground">
                      One-time grant per verified organization to try auto-templates and handwritten bill reading.
                    </p>
                  </div>
                  <Button type="button" size="sm" disabled={claimStarter.isPending} onClick={() => claimStarter.mutate()}>
                    {claimStarter.isPending ? "Claiming…" : "Claim free credits"}
                  </Button>
                </div>
              ) : null}
              {claimStarter.isError ? <FormError error={claimStarter.error} /> : null}
              {claimStarter.data ? (
                <p className="flex items-center gap-1.5 text-sm text-green-700 dark:text-green-400">
                  <CheckCircle2 className="size-4" /> {claimStarter.data.message}
                </p>
              ) : null}

              <label className="flex items-center gap-2 text-sm">
                <input
                  type="checkbox"
                  checked={wallet.data.allow_platform_fallback_after_byok}
                  disabled={updateWallet.isPending}
                  onChange={(e) => updateWallet.mutate({ allow_platform_fallback_after_byok: e.target.checked })}
                />
                If all my personal API keys run out, automatically fall back to my prepaid TallyEntry AI credits.
              </label>
            </>
          ) : null}
        </CardContent>
      </Card>

      {/* Multi-Key Fallback Chain */}
      <Card>
        <CardHeader>
          <CardTitle className="flex items-center gap-2">
            <KeyRound className="size-4 text-primary" /> My API Fallback Chain (BYOK)
          </CardTitle>
          <CardDescription>
            Keys are tried top-to-bottom. If Key #1 runs out of credits or hits a rate limit, TallyEntry automatically tries Key #2. Stored encrypted; only the last 4 characters are shown.
          </CardDescription>
        </CardHeader>
        <CardContent className="space-y-4">
          {keys.isError ? <FormError error={keys.error} /> : null}
          {keyMessage ? <p className="text-sm text-green-700 dark:text-green-400">{keyMessage}</p> : null}
          {testKey.data ? (
            <p className={`text-sm ${testKey.data.ok ? "text-green-700 dark:text-green-400" : "text-destructive"}`}>
              Test result for {testKey.data.key.label}: {testKey.data.message}
              {testKey.data.latency_ms ? ` (${testKey.data.latency_ms} ms)` : ""}
            </p>
          ) : null}
          {testKey.isError ? <FormError error={testKey.error} /> : null}
          {createKey.isError ? <FormError error={createKey.error} /> : null}

          {keyList.length ? (
            <ul className="space-y-2">
              {keyList.map((item: AIKey, idx: number) => (
                <li key={item.id} className="flex flex-wrap items-center justify-between gap-2 rounded-md border p-3 text-sm">
                  <div className="space-y-0.5">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="font-mono text-xs text-muted-foreground">#{idx + 1}</span>
                      <span className="font-medium">{item.label}</span>
                      <Badge variant={statusBadgeVariant(item.status)}>{item.status}</Badge>
                      {!item.is_enabled ? <Badge variant="neutral">Disabled</Badge> : null}
                    </div>
                    <p className="text-xs text-muted-foreground">
                      {item.provider} · <span className="font-mono">{item.key_hint}</span>
                      {item.text_model ? ` · text: ${item.text_model}` : ""}
                      {item.vision_model ? ` · vision: ${item.vision_model}` : ""}
                    </p>
                    {item.last_error_message ? (
                      <p className="text-xs text-destructive">{item.last_error_message}</p>
                    ) : null}
                  </div>
                  <div className="flex flex-wrap items-center gap-1">
                    <Button type="button" size="sm" variant="ghost" disabled={idx === 0 || reorderKeys.isPending} onClick={() => moveKey(idx, -1)} aria-label="Move up">
                      <ArrowUp className="size-3.5" />
                    </Button>
                    <Button type="button" size="sm" variant="ghost" disabled={idx === keyList.length - 1 || reorderKeys.isPending} onClick={() => moveKey(idx, 1)} aria-label="Move down">
                      <ArrowDown className="size-3.5" />
                    </Button>
                    <Button type="button" size="sm" variant="outline" disabled={testKey.isPending} onClick={() => testKey.mutate(item.id)}>
                      Test
                    </Button>
                    {item.status !== "active" ? (
                      <Button type="button" size="sm" variant="outline" disabled={resetKey.isPending} onClick={() => resetKey.mutate(item.id)}>
                        <RefreshCw className="size-3.5" /> Reset
                      </Button>
                    ) : null}
                    <Button
                      type="button"
                      size="sm"
                      variant="ghost"
                      disabled={updateKey.isPending}
                      onClick={() => updateKey.mutate({ id: item.id, is_enabled: !item.is_enabled })}
                    >
                      {item.is_enabled ? "Disable" : "Enable"}
                    </Button>
                    <Button type="button" size="sm" variant="ghost" disabled={deleteKey.isPending} onClick={() => deleteKey.mutate(item.id)} aria-label="Delete key">
                      <Trash2 className="size-3.5 text-destructive" />
                    </Button>
                  </div>
                </li>
              ))}
            </ul>
          ) : (
            <p className="text-sm text-muted-foreground">No personal API keys added yet. TallyEntry will use your prepaid credits when available.</p>
          )}

          <form onSubmit={handleAddKey} className="grid gap-3 rounded-md border bg-muted/20 p-4 sm:grid-cols-2">
            <label className="grid gap-1 text-sm">
              Label
              <Input required value={label} onChange={(e) => setLabel(e.target.value)} placeholder="e.g. Main OpenRouter" />
            </label>
            <label className="grid gap-1 text-sm">
              Provider
              <select
                className="h-9 rounded-md border border-input bg-background px-3 text-sm"
                value={provider}
                onChange={(e) => {
                  const val = e.target.value as "openrouter" | "openai_compatible";
                  setProvider(val);
                  if (val === "openrouter") setBaseUrl("https://openrouter.ai/api/v1");
                }}
              >
                <option value="openrouter">OpenRouter</option>
                <option value="openai_compatible">OpenAI-compatible (HTTPS)</option>
              </select>
            </label>
            <label className="grid gap-1 text-sm sm:col-span-2">
              API Key
              <Input required type="password" value={apiKey} onChange={(e) => setApiKey(e.target.value)} placeholder="sk-or-v1-..." autoComplete="off" />
            </label>
            {provider === "openai_compatible" ? (
              <label className="grid gap-1 text-sm sm:col-span-2">
                HTTPS Base URL
                <Input required value={baseUrl} onChange={(e) => setBaseUrl(e.target.value)} placeholder="https://api.example.com/v1" />
              </label>
            ) : null}
            <label className="grid gap-1 text-sm">
              Text model (optional)
              <Input value={textModel} onChange={(e) => setTextModel(e.target.value)} placeholder="google/gemini-2.5-flash" />
            </label>
            <label className="grid gap-1 text-sm">
              Vision model (optional)
              <Input value={visionModel} onChange={(e) => setVisionModel(e.target.value)} placeholder="google/gemini-2.5-flash" />
            </label>
            <div className="sm:col-span-2">
              <Button type="submit" size="sm" disabled={createKey.isPending || !label.trim() || !apiKey.trim()}>
                <Plus className="size-3.5" /> {createKey.isPending ? "Saving…" : "Add fallback key"}
              </Button>
            </div>
          </form>
        </CardContent>
      </Card>

      {/* Recharge Packs */}
      <Card>
        <CardHeader>
          <CardTitle>Recharge AI Credits (UPI)</CardTitle>
          <CardDescription>Select a pack, scan the QR or pay via UPI, and submit your UTR reference. Admin approves and credits your wallet.</CardDescription>
        </CardHeader>
        <CardContent className="space-y-4">
          <div className="grid gap-3 sm:grid-cols-3">
            {(packs.data ?? []).map((pack) => {
              const selected = activePack?.id === pack.id;
              return (
                <button
                  key={pack.id}
                  type="button"
                  onClick={() => setSelectedPackId(pack.id)}
                  className={`rounded-md border p-3 text-left transition-colors ${selected ? "border-primary bg-primary/5" : "hover:bg-muted/40"}`}
                >
                  <p className="font-medium">{pack.name}</p>
                  <p className="text-xl font-semibold">{formatInr(pack.amount_paise)}</p>
                  <p className="text-xs text-muted-foreground">
                    {pack.credits.toLocaleString()} credits{pack.bonus_credits > 0 ? ` + ${pack.bonus_credits.toLocaleString()} bonus` : ""}
                  </p>
                  {pack.description ? <p className="mt-1 text-xs text-muted-foreground">{pack.description}</p> : null}
                </button>
              );
            })}
          </div>

          {activePack ? (
            <form onSubmit={handleSubmitRecharge} className="space-y-3 rounded-md border bg-muted/20 p-4">
              {upiId && upiUri ? (
                <div className="space-y-3">
                  <div className="flex justify-center rounded-lg border bg-white p-5">
                    <QRCodeSVG
                      value={upiUri}
                      size={256}
                      level="M"
                      title={`UPI payment QR for ${formatInr(activePack.amount_paise)}`}
                      className="h-60 w-60 max-w-full sm:h-64 sm:w-64"
                    />
                  </div>
                  <p className="text-center text-sm">
                    Pay <strong>{formatInr(activePack.amount_paise)}</strong> to UPI ID{" "}
                    <code className="rounded bg-muted px-2 py-1 font-mono font-semibold">{upiId}</code>
                  </p>
                  <p className="text-center text-xs text-muted-foreground">
                    Amount is prefilled in the QR.{" "}
                    <a href={upiUri} className="text-primary underline">
                      Open UPI app
                    </a>
                  </p>
                </div>
              ) : (
                <p className="text-sm text-muted-foreground">Contact admin for UPI details, then enter your UTR payment reference below.</p>
              )}
              <div className="flex flex-wrap gap-2">
                <Input
                  required
                  value={utr}
                  onChange={(e) => setUtr(e.target.value)}
                  placeholder="Enter 12-digit UTR / payment reference"
                  className="max-w-sm"
                />
                <Button type="submit" disabled={submitRecharge.isPending || utr.trim().length < 4}>
                  {submitRecharge.isPending ? "Submitting…" : "Submit recharge request"}
                </Button>
              </div>
              {submitRecharge.isError ? <p className="text-sm text-destructive">{describeError(submitRecharge.error)}</p> : null}
              {rechargeSuccess ? <p className="text-sm text-green-700 dark:text-green-400">{rechargeSuccess}</p> : null}
            </form>
          ) : null}

          {recharges.data?.length ? (
            <div className="space-y-2">
              <p className="text-xs font-medium uppercase text-muted-foreground">Recent recharge requests</p>
              <ul className="space-y-1 text-sm">
                {recharges.data.slice(0, 5).map((r) => (
                  <li key={r.id} className="flex flex-wrap items-center justify-between gap-2 rounded border px-3 py-2">
                    <span>
                      {r.pack_name} · {formatInr(r.amount_paise)} · <span className="font-mono text-xs">{r.payment_reference}</span>
                    </span>
                    <Badge variant={statusBadgeVariant(r.status)}>{r.status}</Badge>
                  </li>
                ))}
              </ul>
            </div>
          ) : null}
        </CardContent>
      </Card>

      {/* Credit Passbook */}
      <Card>
        <CardHeader>
          <CardTitle>Credit Passbook</CardTitle>
          <CardDescription>Immutable log of starter grants, recharges, reserves, refunds, and actual usage deductions.</CardDescription>
        </CardHeader>
        <CardContent>
          {txs.data?.length ? (
            <div className="space-y-3">
              <div className="overflow-x-auto">
                <table className="w-full text-left text-xs">
                  <thead className="border-b text-muted-foreground">
                    <tr>
                      <th className="py-2 pr-3">Type</th>
                      <th className="py-2 pr-3">Change</th>
                      <th className="py-2 pr-3">Balance</th>
                      <th className="py-2 pr-3">Note</th>
                      <th className="py-2">Time</th>
                    </tr>
                  </thead>
                  <tbody>
                    {pagedTxs.rows.map((tx) => (
                      <tr key={tx.id} className="border-b last:border-0">
                        <td className="py-2 pr-3 font-medium">{tx.tx_type}</td>
                        <td className={`py-2 pr-3 font-mono ${tx.credits_delta >= 0 ? "text-green-700 dark:text-green-400" : "text-destructive"}`}>
                          {tx.credits_delta >= 0 ? `+${tx.credits_delta}` : tx.credits_delta}
                        </td>
                        <td className="py-2 pr-3 font-mono">{tx.balance_after}</td>
                        <td className="py-2 pr-3 text-muted-foreground">{tx.note}</td>
                        <td className="py-2 text-muted-foreground">{new Date(tx.created_at).toLocaleString()}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              <Pagination
                page={pagedTxs.page}
                pageSize={DEFAULT_PAGE_SIZE}
                itemCount={pagedTxs.rows.length}
                totalItems={pagedTxs.total}
                onPageChange={setTxPage}
              />
            </div>
          ) : (
            <p className="text-sm text-muted-foreground">No credit transactions yet.</p>
          )}
        </CardContent>
      </Card>
    </div>
  );
}
