"use client";

import { Download, FileUp, ShieldAlert } from "lucide-react";
import Link from "next/link";
import { useState } from "react";
import { z } from "zod";

import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { useBilling } from "@/features/billing/api";
import { hasUploadAccess } from "@/features/billing/plan-access";
import { useActiveCompany } from "@/features/companies/company-selector";
import { apiRequest } from "@/lib/api/client";
import { Input } from "@/components/ui/input";

const validationSchema = z.object({
  voucher_count: z.number(),
  sales_count: z.number(),
  purchase_count: z.number(),
  sales_taxable_value: z.string(),
  purchase_taxable_value: z.string(),
  taxable_value: z.string(),
  tax_total: z.string(),
  tax_by_component: z.record(z.string()),
  invoice_total: z.string(),
  import_ready: z.literal(false),
  note: z.string(),
  vouchers: z.array(z.object({
    voucher_type: z.string(),
    date: z.string(),
    invoice_number: z.string(),
    party: z.object({ ledger_name: z.string() }),
    taxable_value: z.string(),
    invoice_total: z.string(),
    tax_breakdown: z.array(z.object({ component: z.string(), amount: z.string() })),
  })),
});

type Validation = z.infer<typeof validationSchema>;
const API_URL = (process.env.NEXT_PUBLIC_API_URL ?? "").replace(/\/+$/, "");

export function GSTDemoXMLView() {
  const { active, isPending, isError } = useActiveCompany();
  const billing = useBilling();
  const [xml, setXml] = useState("");
  const [fileName, setFileName] = useState("");
  const [result, setResult] = useState<Validation | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const canUpload = hasUploadAccess(billing.data?.status, billing.data?.expires_at);

  async function loadFile(file?: File) {
    if (!file) return;
    if (!canUpload) return;
    setError(null);
    setResult(null);
    if (file.size > 5_000_000) {
      setError("XML file must be 5 MB or smaller");
      return;
    }
    try {
      setXml(await file.text());
      setFileName(file.name);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Could not read the XML file");
    }
  }

  async function validate() {
    if (!active || !xml) return;
    setBusy(true);
    setError(null);
    setResult(null);
    try {
      const validated = await apiRequest(
        `/companies/${active.id}/gst/xml/validate`,
        validationSchema,
        { method: "POST", body: { xml } },
      );
      setResult(validated);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "XML validation failed");
    } finally {
      setBusy(false);
    }
  }

  async function exportXml() {
    if (!active || !xml) return;
    setBusy(true);
    setError(null);
    try {
      const response = await fetch(`${API_URL}/api/v1/companies/${active.id}/gst/xml/export`, {
        method: "POST",
        credentials: "include",
        headers: { "Content-Type": "application/json", Accept: "application/xml" },
        body: JSON.stringify({ xml }),
      });
      if (!response.ok) {
        const body = await response.json().catch(() => null) as { detail?: string } | null;
        throw new Error(body?.detail ?? `Export failed (${response.status})`);
      }
      const blob = await response.blob();
      const url = URL.createObjectURL(blob);
      const anchor = document.createElement("a");
      anchor.href = url;
      anchor.download = "tallyentry-gst-demo.xml";
      anchor.click();
      URL.revokeObjectURL(url);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "XML export failed");
    } finally {
      setBusy(false);
    }
  }

  if (isPending) return <p className="text-sm text-muted-foreground">Loading company…</p>;
  if (isError) return <p role="alert" className="text-sm text-destructive">Could not load companies.</p>;
  if (!active) return <p className="text-sm text-muted-foreground">Select a Tally company before validating GST XML.</p>;

  return (
    <div className="space-y-4">
      <Card className="border-amber-500/40">
        <CardHeader>
          <CardTitle className="flex items-center gap-2"><ShieldAlert aria-hidden /> Demo XML only — not a Tally import</CardTitle>
          <CardDescription>
            This tool validates and exports the illustrative TallyEntry GST XML format. It does not post vouchers to Tally.
            TallyPrime 7.2 XML import/export will be added after you provide real exported samples.
          </CardDescription>
        </CardHeader>
        <CardContent className="space-y-3">
          <label className="grid gap-1 text-xs text-muted-foreground">
            Select demo XML (maximum 5 MB)
            <Input type="file" accept=".xml,text/xml,application/xml" disabled={!canUpload} onChange={(event) => void loadFile(event.target.files?.[0])} />
          </label>
          {billing.isError ? (
            <p role="alert" className="text-sm text-destructive">Could not verify your subscription, so file uploads are disabled.</p>
          ) : !billing.isPending && !canUpload ? (
            <p role="status" className="text-sm text-warning">
              An active free trial or subscription is required to upload files. <Link className="underline" href="/subscription">Go to Billing &amp; Subscription</Link> to renew.
            </p>
          ) : null}
          {fileName ? <p className="text-xs text-muted-foreground">Loaded: {fileName}</p> : null}
          <div className="flex flex-wrap gap-2">
            <Button onClick={() => void validate()} disabled={!canUpload || !xml || busy}><FileUp />{busy ? "Working…" : "Validate XML"}</Button>
            <Button variant="outline" onClick={() => void exportXml()} disabled={!canUpload || !xml || busy}><Download />Export canonical demo XML</Button>
          </div>
          {error ? <p role="alert" className="text-sm text-destructive">{error}</p> : null}
        </CardContent>
      </Card>

      {result ? (
        <>
          <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-5">
            {[
              ["Vouchers", result.voucher_count],
              ["Sales / purchases", `${result.sales_count} / ${result.purchase_count}`],
              ["Sales / purchase taxable", `${result.sales_taxable_value} / ${result.purchase_taxable_value}`],
              ["GST by component", Object.entries(result.tax_by_component).map(([name, value]) => `${name} ${value}`).join(" · ") || "0"],
              ["GST / invoice total", `${result.tax_total} / ${result.invoice_total}`],
            ].map(([label, value]) => (
              <Card key={String(label)}><CardContent className="p-4">
                <p className="text-xs text-muted-foreground">{label}</p>
                <p className="num mt-1 text-lg font-semibold">{value}</p>
              </CardContent></Card>
            ))}
          </div>
          <Card>
            <CardHeader><CardTitle>Validated vouchers</CardTitle><CardDescription>{result.note}</CardDescription></CardHeader>
            <CardContent className="overflow-x-auto">
              <table className="w-full text-left text-sm">
                <thead><tr className="border-b text-xs text-muted-foreground">
                  <th className="py-2 pr-3">Type</th><th className="py-2 pr-3">Date</th><th className="py-2 pr-3">Invoice</th>
                  <th className="py-2 pr-3">Party</th><th className="py-2 pr-3">Taxable</th><th className="py-2">Total</th>
                </tr></thead>
                <tbody>{result.vouchers.map((voucher) => (
                  <tr className="border-b last:border-0" key={`${voucher.voucher_type}-${voucher.invoice_number}`}>
                    <td className="py-2 pr-3">{voucher.voucher_type}</td><td className="py-2 pr-3">{voucher.date}</td>
                    <td className="py-2 pr-3">{voucher.invoice_number}</td><td className="py-2 pr-3">{voucher.party.ledger_name}</td>
                    <td className="num py-2 pr-3">{voucher.taxable_value}</td><td className="num py-2">{voucher.invoice_total}</td>
                  </tr>
                ))}</tbody>
              </table>
            </CardContent>
          </Card>
        </>
      ) : null}
    </div>
  );
}
