"use client";

import { ArrowDown, ArrowUp, Plus, RefreshCw, Trash2 } from "lucide-react";
import { useEffect, useState } from "react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { FormError } from "@/features/auth/form-error";

import {
  useAdminAdjustAiWallet,
  useAdminAiAnalytics,
  useAdminAiKeys,
  useAdminAiRecharges,
  useAdminAiSettings,
  useCreateAdminAiKey,
  useDecideAdminAiRecharge,
  useDeleteAdminAiKey,
  useReorderAdminAiKeys,
  useResetAdminAiKey,
  useTestAdminAiKey,
  useUpdateAdminAiKey,
  useUpdateAdminAiSettings,
  type AIKey,
} from "./api";

function badgeVariant(status: string): "success" | "warning" | "destructive" | "neutral" {
  if (status === "active" || status === "approved") return "success";
  if (status === "rate_limited" || status === "pending") return "warning";
  if (status === "exhausted" || status === "invalid" || status === "rejected") return "destructive";
  return "neutral";
}

export function AdminAiView({ isAdmin }: { isAdmin: boolean }) {
  const analytics = useAdminAiAnalytics(isAdmin);
  const settings = useAdminAiSettings(isAdmin);
  const updateSettings = useUpdateAdminAiSettings();
  const keys = useAdminAiKeys(isAdmin);
  const createKey = useCreateAdminAiKey();
  const updateKey = useUpdateAdminAiKey();
  const deleteKey = useDeleteAdminAiKey();
  const reorderKeys = useReorderAdminAiKeys();
  const testKey = useTestAdminAiKey();
  const resetKey = useResetAdminAiKey();
  const [rechargeStatus, setRechargeStatus] = useState<"pending" | "approved" | "rejected" | "all">("pending");
  const recharges = useAdminAiRecharges(isAdmin, rechargeStatus);
  const decideRecharge = useDecideAdminAiRecharge();
  const adjustWallet = useAdminAdjustAiWallet();

  // Key form
  const [label, setLabel] = useState("");
  const [provider, setProvider] = useState<"openrouter" | "openai_compatible">("openrouter");
  const [baseUrl, setBaseUrl] = useState("https://openrouter.ai/api/v1");
  const [apiKey, setApiKey] = useState("");
  const [textModel, setTextModel] = useState("");
  const [visionModel, setVisionModel] = useState("");

  // Settings form
  const [freeStarter, setFreeStarter] = useState("500");
  const [fxRate, setFxRate] = useState("84");
  const [markup, setMarkup] = useState("3");
  const [creditsPerInr, setCreditsPerInr] = useState("100");
  const [defaultText, setDefaultText] = useState("");
  const [defaultVision, setDefaultVision] = useState("");
  const [defaultFallback, setDefaultFallback] = useState("");
  const [dataCollectionPolicy, setDataCollectionPolicy] = useState<"deny" | "allow">("deny");
  const [maxVisionPages, setMaxVisionPages] = useState("20");
  const [upiId, setUpiId] = useState("");
  const [byokSubOnly, setByokSubOnly] = useState(false);

  // Manual adjust form
  const [adjOrgId, setAdjOrgId] = useState("");
  const [adjDelta, setAdjDelta] = useState("");
  const [adjReason, setAdjReason] = useState("");

  useEffect(() => {
    if (!settings.data) return;
    setFreeStarter(String(settings.data.free_starter_credits));
    setFxRate(String(settings.data.usd_to_inr_rate));
    setMarkup(String(settings.data.markup_multiplier));
    setCreditsPerInr(String(settings.data.credits_per_inr));
    setDefaultText(settings.data.default_text_model);
    setDefaultVision(settings.data.default_vision_model);
    setDefaultFallback(settings.data.default_fallback_model);
    setDataCollectionPolicy(settings.data.data_collection_policy === "allow" ? "allow" : "deny");
    setMaxVisionPages(String(settings.data.max_vision_pages));
    setUpiId(settings.data.upi_id);
    setByokSubOnly(settings.data.byok_requires_active_subscription);
  }, [settings.data]);

  const keyList = keys.data ?? [];

  function moveKey(index: number, dir: -1 | 1) {
    const next = [...keyList];
    const target = index + dir;
    if (target < 0 || target >= next.length) return;
    const a = next[index];
    const b = next[target];
    if (!a || !b) return;
    next[index] = b;
    next[target] = a;
    reorderKeys.mutate(next.map((k) => k.id));
  }

  return (
    <div className="space-y-6">
      {/* Profit & Usage Analytics */}
      <Card>
        <CardHeader>
          <CardTitle>AI Profit & Gateway Analytics</CardTitle>
          <CardDescription>Live recharge revenue versus actual OpenRouter spend and cache savings.</CardDescription>
        </CardHeader>
        <CardContent>
          {analytics.isError ? <FormError error={analytics.error} /> : null}
          {analytics.data ? (
            <div className="grid gap-3 sm:grid-cols-4">
              <div className="rounded-md border p-3">
                <p className="text-xs text-muted-foreground">Recharge revenue</p>
                <p className="text-xl font-semibold">₹{analytics.data.recharge_revenue_inr.toFixed(2)}</p>
              </div>
              <div className="rounded-md border p-3">
                <p className="text-xs text-muted-foreground">OpenRouter spend</p>
                <p className="text-xl font-semibold">₹{analytics.data.openrouter_spend_inr.toFixed(2)}</p>
                <p className="text-xs text-muted-foreground">${analytics.data.openrouter_spend_usd.toFixed(4)} USD</p>
              </div>
              <div className="rounded-md border p-3">
                <p className="text-xs text-muted-foreground">Net AI profit</p>
                <p className={`text-xl font-semibold ${analytics.data.net_profit_inr >= 0 ? "text-green-700 dark:text-green-400" : "text-destructive"}`}>
                  ₹{analytics.data.net_profit_inr.toFixed(2)}
                </p>
              </div>
              <div className="rounded-md border p-3">
                <p className="text-xs text-muted-foreground">Calls / Cache hits</p>
                <p className="text-xl font-semibold">
                  {analytics.data.total_calls} / {analytics.data.cached_calls}
                </p>
                <p className="text-xs text-muted-foreground">
                  BYOK: {analytics.data.byok_calls} · Platform: {analytics.data.platform_calls}
                </p>
              </div>
            </div>
          ) : null}
        </CardContent>
      </Card>

      {/* Platform Fallback Key Pool */}
      <Card>
        <CardHeader>
          <CardTitle>Platform API Fallback Loop ({keyList.length})</CardTitle>
          <CardDescription>
            Keys execute in priority order (#1 → #2 → ...). Exhausted or rate-limited keys automatically cool down and roll to the next key.
          </CardDescription>
        </CardHeader>
        <CardContent className="space-y-4">
          {createKey.isError ? <FormError error={createKey.error} /> : null}
          {testKey.data ? (
            <p className={`text-sm ${testKey.data.ok ? "text-green-700 dark:text-green-400" : "text-destructive"}`}>
              {testKey.data.key.label}: {testKey.data.message}
            </p>
          ) : null}
          {keyList.length ? (
            <ul className="space-y-2">
              {keyList.map((item: AIKey, idx: number) => (
                <li key={item.id} className="flex flex-wrap items-center justify-between gap-2 rounded-md border p-3 text-sm">
                  <div>
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="font-mono text-xs text-muted-foreground">#{idx + 1}</span>
                      <span className="font-medium">{item.label}</span>
                      <Badge variant={badgeVariant(item.status)}>{item.status}</Badge>
                      {!item.is_enabled ? <Badge variant="neutral">Disabled</Badge> : null}
                    </div>
                    <p className="text-xs text-muted-foreground font-mono">
                      {item.provider} · {item.key_hint}
                      {item.text_model ? ` · ${item.text_model}` : ""}
                      {item.provider === "openai_compatible" ? ` · ${item.base_url}` : ""}
                    </p>
                    {item.last_error_message ? <p className="text-xs text-destructive">{item.last_error_message}</p> : null}
                  </div>
                  <div className="flex flex-wrap gap-1">
                    <Button type="button" size="sm" variant="ghost" disabled={idx === 0} onClick={() => moveKey(idx, -1)}>
                      <ArrowUp className="size-3.5" />
                    </Button>
                    <Button type="button" size="sm" variant="ghost" disabled={idx === keyList.length - 1} onClick={() => moveKey(idx, 1)}>
                      <ArrowDown className="size-3.5" />
                    </Button>
                    <Button type="button" size="sm" variant="outline" disabled={testKey.isPending} onClick={() => testKey.mutate(item.id)}>
                      Test
                    </Button>
                    {item.status !== "active" ? (
                      <Button type="button" size="sm" variant="outline" onClick={() => resetKey.mutate(item.id)}>
                        <RefreshCw className="size-3.5" /> Reset
                      </Button>
                    ) : null}
                    <Button type="button" size="sm" variant="ghost" onClick={() => updateKey.mutate({ id: item.id, is_enabled: !item.is_enabled })}>
                      {item.is_enabled ? "Disable" : "Enable"}
                    </Button>
                    <Button type="button" size="sm" variant="ghost" onClick={() => deleteKey.mutate(item.id)}>
                      <Trash2 className="size-3.5 text-destructive" />
                    </Button>
                  </div>
                </li>
              ))}
            </ul>
          ) : (
            <p className="text-sm text-muted-foreground">No platform keys in DB yet. Add OpenRouter or any OpenAI-compatible API key below (Gemini, OpenAI, Groq, DeepSeek, etc.).</p>
          )}

          <form
            className="grid gap-3 rounded-md border bg-muted/20 p-4 sm:grid-cols-2"
            onSubmit={(e) => {
              e.preventDefault();
              createKey.mutate(
                {
                  label: label.trim(),
                  provider,
                  base_url: provider === "openrouter" ? "https://openrouter.ai/api/v1" : baseUrl.trim(),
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
                  },
                },
              );
            }}
          >
            <label className="grid gap-1 text-xs">
              Label
              <Input required value={label} onChange={(e) => setLabel(e.target.value)} placeholder="e.g. OpenRouter #1, Gemini Studio, Groq Backup" />
            </label>
            <label className="grid gap-1 text-xs">
              Provider
              <select
                className="h-9 rounded-md border border-input bg-background px-3 text-sm"
                value={provider}
                onChange={(e) => {
                  const val = e.target.value as "openrouter" | "openai_compatible";
                  setProvider(val);
                  if (val === "openrouter") {
                    setBaseUrl("https://openrouter.ai/api/v1");
                  } else if (baseUrl === "https://openrouter.ai/api/v1") {
                    setBaseUrl("");
                  }
                }}
              >
                <option value="openrouter">OpenRouter</option>
                <option value="openai_compatible">OpenAI-compatible HTTPS (Gemini, OpenAI, Groq, DeepSeek…)</option>
              </select>
            </label>
            {provider === "openai_compatible" ? (
              <div className="grid gap-1 text-xs sm:col-span-2">
                <span>HTTPS Base URL (must not include `/chat/completions`)</span>
                <Input
                  required
                  value={baseUrl}
                  onChange={(e) => setBaseUrl(e.target.value)}
                  placeholder="https://generativelanguage.googleapis.com/v1beta/openai"
                />
                <div className="flex flex-wrap gap-1.5 pt-1">
                  {[
                    { name: "Gemini", url: "https://generativelanguage.googleapis.com/v1beta/openai" },
                    { name: "OpenAI", url: "https://api.openai.com/v1" },
                    { name: "Groq", url: "https://api.groq.com/openai/v1" },
                    { name: "DeepSeek", url: "https://api.deepseek.com/v1" },
                    { name: "Mistral", url: "https://api.mistral.ai/v1" },
                  ].map((preset) => (
                    <Button key={preset.name} type="button" size="sm" variant="outline" className="h-6 px-2 text-[11px]" onClick={() => setBaseUrl(preset.url)}>
                      {preset.name}
                    </Button>
                  ))}
                </div>
              </div>
            ) : null}
            <label className="grid gap-1 text-xs sm:col-span-2">
              API Key
              <Input required type="password" value={apiKey} onChange={(e) => setApiKey(e.target.value)} placeholder="sk-... / AIza... / gsk_..." autoComplete="off" />
            </label>
            <label className="grid gap-1 text-xs">
              Text model {provider === "openai_compatible" ? "(recommended)" : "(optional)"}
              <Input value={textModel} onChange={(e) => setTextModel(e.target.value)} placeholder={provider === "openai_compatible" ? "e.g. gpt-4o-mini / gemini-2.5-flash" : "Text model override (optional)"} />
            </label>
            <label className="grid gap-1 text-xs">
              Vision model {provider === "openai_compatible" ? "(recommended)" : "(optional)"}
              <Input value={visionModel} onChange={(e) => setVisionModel(e.target.value)} placeholder={provider === "openai_compatible" ? "e.g. gpt-4o-mini / gemini-2.5-flash" : "Vision model override (optional)"} />
            </label>
            <div className="sm:col-span-2">
              <Button type="submit" size="sm" disabled={createKey.isPending}>
                <Plus className="size-3.5" /> Add platform key
              </Button>
            </div>
          </form>
        </CardContent>
      </Card>

      {/* Pricing & Free Starter Settings */}
      <Card>
        <CardHeader>
          <CardTitle>Pricing, Markup & Free Starter Credits</CardTitle>
        </CardHeader>
        <CardContent>
          <form
            className="grid gap-3 sm:grid-cols-3"
            onSubmit={(e) => {
              e.preventDefault();
              updateSettings.mutate({
                free_starter_credits: Number(freeStarter) || 0,
                usd_to_inr_rate: Number(fxRate) || 84,
                markup_multiplier: Number(markup) || 3,
                credits_per_inr: Number(creditsPerInr) || 100,
                default_text_model: defaultText.trim(),
                default_vision_model: defaultVision.trim(),
                default_fallback_model: defaultFallback.trim(),
                data_collection_policy: dataCollectionPolicy,
                max_vision_pages: Math.min(20, Math.max(1, Number(maxVisionPages) || 20)),
                upi_id: upiId.trim(),
                byok_requires_active_subscription: byokSubOnly,
              });
            }}
          >
            <label className="grid gap-1 text-xs">
              Free starter credits
              <Input type="number" value={freeStarter} onChange={(e) => setFreeStarter(e.target.value)} />
            </label>
            <label className="grid gap-1 text-xs">
              USD → INR rate
              <Input type="number" step="0.1" value={fxRate} onChange={(e) => setFxRate(e.target.value)} />
            </label>
            <label className="grid gap-1 text-xs">
              Markup multiplier (e.g. 3.0×)
              <Input type="number" step="0.1" value={markup} onChange={(e) => setMarkup(e.target.value)} />
            </label>
            <label className="grid gap-1 text-xs">
              Credits per ₹1
              <Input type="number" value={creditsPerInr} onChange={(e) => setCreditsPerInr(e.target.value)} />
            </label>
            <label className="grid gap-1 text-xs">
              UPI ID for recharges
              <Input value={upiId} onChange={(e) => setUpiId(e.target.value)} />
            </label>
            <label className="grid gap-1 text-xs">
              Default text model
              <Input value={defaultText} onChange={(e) => setDefaultText(e.target.value)} />
            </label>
            <label className="grid gap-1 text-xs">
              Default vision model
              <Input value={defaultVision} onChange={(e) => setDefaultVision(e.target.value)} />
            </label>
            <label className="grid gap-1 text-xs">
              Fallback model (bad JSON retry)
              <Input value={defaultFallback} onChange={(e) => setDefaultFallback(e.target.value)} />
            </label>
            <label className="grid gap-1 text-xs">
              Data collection policy (OpenRouter)
              <select
                className="h-9 rounded-md border border-input bg-background px-3 text-sm"
                value={dataCollectionPolicy}
                onChange={(e) => setDataCollectionPolicy(e.target.value === "allow" ? "allow" : "deny")}
              >
                <option value="deny">deny — Strict privacy / ZDR (paid models)</option>
                <option value="allow">allow — Required for most :free models</option>
              </select>
            </label>
            <label className="grid gap-1 text-xs">
              Max AI OCR pages / PDF (1–20)
              <Input type="number" min={1} max={20} value={maxVisionPages} onChange={(e) => setMaxVisionPages(e.target.value)} />
            </label>
            <label className="flex items-center gap-2 pt-5 text-xs">
              <input type="checkbox" checked={byokSubOnly} onChange={(e) => setByokSubOnly(e.target.checked)} />
              Require active subscription for BYOK
            </label>
            <div className="sm:col-span-3">
              <Button type="submit" size="sm" disabled={updateSettings.isPending}>
                {updateSettings.isPending ? "Saving…" : "Save AI settings"}
              </Button>
              {updateSettings.isSuccess ? <span className="ml-3 text-xs text-green-700">Saved.</span> : null}
              {updateSettings.isError ? <FormError error={updateSettings.error} /> : null}
            </div>
          </form>
        </CardContent>
      </Card>

      {/* Pending UPI Recharges */}
      <Card>
        <CardHeader>
          <div className="flex flex-wrap items-center justify-between gap-2">
            <CardTitle>AI Credit Recharges</CardTitle>
            <div className="flex gap-1">
              {(["pending", "approved", "rejected", "all"] as const).map((s) => (
                <Button key={s} size="sm" variant={rechargeStatus === s ? "default" : "outline"} onClick={() => setRechargeStatus(s)}>
                  {s}
                </Button>
              ))}
            </div>
          </div>
        </CardHeader>
        <CardContent className="space-y-2">
          {recharges.data?.length ? (
            recharges.data.map((r) => (
              <div key={r.id} className="flex flex-wrap items-center justify-between gap-2 rounded-md border p-3 text-sm">
                <div>
                  <p className="font-medium">
                    {r.organization_name || r.organization_id} — {r.pack_name} (₹{(r.amount_paise / 100).toFixed(2)} → +{r.credits_to_add.toLocaleString()} credits)
                  </p>
                  <p className="font-mono text-xs text-muted-foreground">UTR: {r.payment_reference}</p>
                </div>
                <div className="flex items-center gap-2">
                  <Badge variant={badgeVariant(r.status)}>{r.status}</Badge>
                  {r.status === "pending" ? (
                    <>
                      <Button size="sm" disabled={decideRecharge.isPending} onClick={() => decideRecharge.mutate({ id: r.id, action: "approve" })}>
                        Approve
                      </Button>
                      <Button size="sm" variant="outline" disabled={decideRecharge.isPending} onClick={() => decideRecharge.mutate({ id: r.id, action: "reject" })}>
                        Reject
                      </Button>
                    </>
                  ) : null}
                </div>
              </div>
            ))
          ) : (
            <p className="text-sm text-muted-foreground">No {rechargeStatus === "all" ? "" : rechargeStatus} recharge requests.</p>
          )}
        </CardContent>
      </Card>

      {/* Manual Credit Adjustment */}
      <Card>
        <CardHeader>
          <CardTitle>Manual Credit Adjustment</CardTitle>
          <CardDescription>Grant bonus credits or deduct credits for any organization (audited in Admin Audit Log).</CardDescription>
        </CardHeader>
        <CardContent>
          <form
            className="grid gap-3 sm:grid-cols-3"
            onSubmit={(e) => {
              e.preventDefault();
              adjustWallet.mutate(
                { organizationId: adjOrgId.trim(), credits_delta: Number(adjDelta), reason: adjReason.trim() },
                {
                  onSuccess: () => {
                    setAdjDelta("");
                    setAdjReason("");
                  },
                },
              );
            }}
          >
            <Input required value={adjOrgId} onChange={(e) => setAdjOrgId(e.target.value)} placeholder="Organization UUID" />
            <Input required type="number" value={adjDelta} onChange={(e) => setAdjDelta(e.target.value)} placeholder="Credits delta (e.g. 1000 or -200)" />
            <Input required value={adjReason} onChange={(e) => setAdjReason(e.target.value)} placeholder="Reason (required)" />
            <div className="sm:col-span-3">
              <Button type="submit" size="sm" disabled={adjustWallet.isPending}>Apply adjustment</Button>
              {adjustWallet.isError ? <FormError error={adjustWallet.error} /> : null}
              {adjustWallet.isSuccess ? <span className="ml-3 text-xs text-green-700">Adjusted. New balance: {adjustWallet.data.balance_credits}</span> : null}
            </div>
          </form>
        </CardContent>
      </Card>
    </div>
  );
}
