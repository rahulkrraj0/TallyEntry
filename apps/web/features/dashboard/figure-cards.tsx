"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { AlertCircle, RefreshCw } from "lucide-react";
import Link from "next/link";
import { useState } from "react";
import { z } from "zod";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";
import { useActiveCompany } from "@/features/companies/company-selector";
import { useConnectors } from "@/features/connectors/api";
import { apiRequest } from "@/lib/api/client";
import { describeError } from "@/lib/api/errors";
import { formatAmount, formatDate, formatRelative } from "@/lib/utils/format";

import { isPositiveDecimal, type BalanceSide } from "./summary-math";

const DASHBOARD_STALE_MS = 2 * 60_000;

const balanceSchema = z.object({
  amount: z.string(),
  side: z.enum(["Dr", "Cr", ""]),
});

const registerSummarySchema = z.object({
  total_amount: z.string(),
  live_count: z.number(),
  cancelled_count: z.number(),
});

const outstandingSummarySchema = z.object({
  total_due: z.string(),
  total_advance: z.string(),
  net_due: z.string(),
  party_count: z.number(),
});

const balanceSummarySchema = z.object({
  balance: balanceSchema,
  ledger_count: z.number(),
});

const dashboardSummarySchema = z.object({
  from_date: z.string(),
  to_date: z.string(),
  generated_at: z.string(),
  cached: z.boolean().default(false),
  sales: registerSummarySchema.nullable(),
  purchases: registerSummarySchema.nullable(),
  vouchers_error: z.string().nullable(),
  receivables: outstandingSummarySchema,
  payables: outstandingSummarySchema,
  cash: balanceSummarySchema,
  bank: balanceSummarySchema,
});

type DashboardSummary = z.infer<typeof dashboardSummarySchema>;

interface SummaryCardProps {
  label: string;
  href: string;
  value?: string;
  side?: BalanceSide;
  subtitle?: string;
  loading?: boolean;
  mutedStatus?: string;
  errorText?: string;
}

function SummaryCard({
  label,
  href,
  value,
  side,
  subtitle,
  loading,
  mutedStatus,
  errorText,
}: SummaryCardProps) {
  return (
    <Link href={href} className="group block rounded-lg focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring">
      <Card className="h-full transition-colors group-hover:border-primary/40">
        <CardContent className="space-y-2 p-5">
          <div className="flex items-center justify-between gap-2">
            <p className="text-xs font-medium text-muted-foreground">{label}</p>
            {errorText ? (
              <Badge variant="warning">Unavailable</Badge>
            ) : mutedStatus ? (
              <Badge variant="neutral">{mutedStatus}</Badge>
            ) : null}
          </div>
          {loading ? (
            <div className="space-y-2 pt-0.5">
              <Skeleton className="h-8 w-32" />
              <Skeleton className="h-3.5 w-40" />
            </div>
          ) : errorText ? (
            <>
              <p className="num text-2xl font-semibold text-muted-foreground/60" aria-label="Unavailable">
                —
              </p>
              <p className="line-clamp-2 text-xs text-muted-foreground">{errorText}</p>
            </>
          ) : mutedStatus ? (
            <>
              <p className="num text-2xl font-semibold text-muted-foreground/60" aria-label={mutedStatus}>
                —
              </p>
              {subtitle ? <p className="text-xs text-muted-foreground">{subtitle}</p> : null}
            </>
          ) : (
            <>
              <p className="num flex items-baseline gap-1.5 text-2xl font-semibold tracking-tight">
                <span>₹ {value ?? "0.00"}</span>
                {side ? (
                  <span className={`text-xs font-medium ${side === "Cr" ? "text-warning" : "text-muted-foreground"}`}>
                    {side}
                  </span>
                ) : null}
              </p>
              {subtitle ? <p className="text-xs text-muted-foreground">{subtitle}</p> : null}
            </>
          )}
        </CardContent>
      </Card>
    </Link>
  );
}

function registerSubtitle(
  data: DashboardSummary,
  entry: z.infer<typeof registerSummarySchema>,
): string {
  const period = `${formatDate(data.from_date)} – ${formatDate(data.to_date)}`;
  const countLabel = `${entry.live_count} ${entry.live_count === 1 ? "voucher" : "vouchers"}`;
  if (entry.cancelled_count > 0) {
    return `${period} · ${countLabel} (${entry.cancelled_count} cancelled)`;
  }
  return `${period} · ${countLabel}`;
}

function outstandingSubtitle(entry: z.infer<typeof outstandingSummarySchema>): string {
  const partyLabel = `${entry.party_count} ${entry.party_count === 1 ? "party" : "parties"}`;
  if (isPositiveDecimal(entry.total_advance)) {
    return `${partyLabel} · Adv: ₹ ${formatAmount(entry.total_advance)}`;
  }
  return partyLabel;
}

export function FigureCards() {
  const queryClient = useQueryClient();
  const { data: companies, active, isPending: companiesPending, isError: companiesError } = useActiveCompany();
  const connectorsQuery = useConnectors();
  const [refreshing, setRefreshing] = useState(false);
  const [refreshError, setRefreshError] = useState<string | null>(null);

  const companyId = active?.id ?? null;
  const connector = active
    ? connectorsQuery.data?.find((c) => c.id === active.connector_id) ?? null
    : null;
  const connectorOnline = Boolean(connector && connector.online && !connector.revoked);
  const connectorReady = !connectorsQuery.isPending;
  const canFetch = Boolean(companyId && connectorOnline);
  const isOffline = Boolean(companyId && connectorReady && !connectorOnline);
  const queryKey = ["dashboard-summary", companyId] as const;

  const summaryQuery = useQuery({
    queryKey,
    enabled: canFetch,
    staleTime: DASHBOARD_STALE_MS,
    refetchOnWindowFocus: false,
    retry: false,
    queryFn: ({ signal }) =>
      apiRequest(`/companies/${companyId}/reports/dashboard-summary`, dashboardSummarySchema, { signal }),
  });

  const handleRefresh = async () => {
    setRefreshError(null);
    if (!companyId) return;
    setRefreshing(true);
    try {
      const connectorResult = await connectorsQuery.refetch();
      const latestConnector = connectorResult.data?.find((c) => c.id === active?.connector_id);
      if (!latestConnector?.online || latestConnector.revoked) return;
      const fresh = await apiRequest(
        `/companies/${companyId}/reports/dashboard-summary?refresh=true`,
        dashboardSummarySchema,
      );
      queryClient.setQueryData(queryKey, fresh);
    } catch (err) {
      setRefreshError(describeError(err));
    } finally {
      setRefreshing(false);
    }
  };

  if (companiesPending) {
    return (
      <section aria-labelledby="figures-heading" className="grid gap-3 sm:grid-cols-2 xl:grid-cols-3">
        <h2 id="figures-heading" className="sr-only">
          Accounting figures
        </h2>
        {["Total Sales", "Total Purchases", "Receivables", "Payables", "Cash Balance", "Bank Balance"].map((label) => (
          <SummaryCard key={label} label={label} href="/dashboard" loading />
        ))}
      </section>
    );
  }

  if (companiesError) {
    return (
      <Card>
        <CardContent className="p-5 text-sm text-destructive">
          Could not load your companies. Refresh the page and try again.
        </CardContent>
      </Card>
    );
  }

  if (!active) {
    return (
      <Card>
        <CardContent className="flex flex-wrap items-center justify-between gap-3 p-5">
          <p className="text-sm text-muted-foreground">
            {companies && companies.length === 0
              ? "Discover a Tally company to see live sales, purchases, receivables, payables, cash, and bank totals."
              : "Select a Tally company from the top bar to load live accounting figures."}
          </p>
          <Button asChild size="sm" variant="outline">
            <Link href="/companies">Manage companies</Link>
          </Button>
        </CardContent>
      </Card>
    );
  }

  const waitingForConnector = !connectorReady;
  const isLoading = waitingForConnector || (canFetch && summaryQuery.isPending && !summaryQuery.data);
  const isFetching = refreshing || summaryQuery.isFetching;
  const data = summaryQuery.data;
  const bannerError = refreshError ?? (summaryQuery.isError ? describeError(summaryQuery.error) : null);

  return (
    <section aria-labelledby="figures-heading" className="space-y-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2">
          <h2 id="figures-heading" className="text-sm font-medium text-foreground">
            {active.display_name || active.name}
          </h2>
          {isOffline ? (
            <Badge variant="neutral">Connector offline</Badge>
          ) : data?.generated_at ? (
            <span className="text-xs text-muted-foreground">
              Updated {formatRelative(data.generated_at)}
              {data.cached ? " (cached)" : ""}
            </span>
          ) : null}
        </div>
        <Button type="button" variant="outline" size="sm" onClick={() => void handleRefresh()} disabled={isFetching}>
          <RefreshCw className={`h-3.5 w-3.5 ${isFetching ? "animate-spin" : ""}`} />
          Refresh
        </Button>
      </div>

      {bannerError ? (
        <div
          role="alert"
          className="flex flex-wrap items-center justify-between gap-3 rounded-md border border-warning/30 bg-warning/10 px-4 py-2.5 text-sm"
        >
          <div className="flex items-start gap-2">
            <AlertCircle className="mt-0.5 h-4 w-4 shrink-0 text-warning" />
            <p className="text-foreground">{bannerError}</p>
          </div>
          <Button type="button" variant="outline" size="sm" onClick={() => void handleRefresh()} disabled={isFetching}>
            Try again
          </Button>
        </div>
      ) : null}

      <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-3">
        <SummaryCard
          label="Total Sales"
          href="/reports/sales-register"
          loading={isLoading}
          mutedStatus={isOffline ? "Offline" : !data && bannerError ? "Paused" : undefined}
          errorText={data && !data.sales ? data.vouchers_error ?? "Could not load sales summary" : undefined}
          value={data?.sales ? formatAmount(data.sales.total_amount) : undefined}
          subtitle={data?.sales ? registerSubtitle(data, data.sales) : isOffline ? "Connector offline" : undefined}
        />
        <SummaryCard
          label="Total Purchases"
          href="/reports/purchase-register"
          loading={isLoading}
          mutedStatus={isOffline ? "Offline" : !data && bannerError ? "Paused" : undefined}
          errorText={data && !data.purchases ? data.vouchers_error ?? "Could not load purchase summary" : undefined}
          value={data?.purchases ? formatAmount(data.purchases.total_amount) : undefined}
          subtitle={data?.purchases ? registerSubtitle(data, data.purchases) : isOffline ? "Connector offline" : undefined}
        />
        <SummaryCard
          label="Receivables"
          href="/reports/receivables"
          loading={isLoading}
          mutedStatus={isOffline ? "Offline" : !data && bannerError ? "Paused" : undefined}
          value={data ? formatAmount(data.receivables.total_due) : undefined}
          subtitle={data ? outstandingSubtitle(data.receivables) : isOffline ? "Connector offline" : undefined}
        />
        <SummaryCard
          label="Payables"
          href="/reports/payables"
          loading={isLoading}
          mutedStatus={isOffline ? "Offline" : !data && bannerError ? "Paused" : undefined}
          value={data ? formatAmount(data.payables.total_due) : undefined}
          subtitle={data ? outstandingSubtitle(data.payables) : isOffline ? "Connector offline" : undefined}
        />
        <SummaryCard
          label="Cash Balance"
          href="/reports/cash-book"
          loading={isLoading}
          mutedStatus={isOffline ? "Offline" : !data && bannerError ? "Paused" : undefined}
          value={data ? formatAmount(data.cash.balance.amount) : undefined}
          side={data?.cash.balance.side}
          subtitle={
            data
              ? data.cash.ledger_count === 0
                ? "No cash ledgers found"
                : `${data.cash.ledger_count} cash ${data.cash.ledger_count === 1 ? "ledger" : "ledgers"}`
              : isOffline
                ? "Connector offline"
                : undefined
          }
        />
        <SummaryCard
          label="Bank Balance"
          href="/reports/bank-book"
          loading={isLoading}
          mutedStatus={isOffline ? "Offline" : !data && bannerError ? "Paused" : undefined}
          value={data ? formatAmount(data.bank.balance.amount) : undefined}
          side={data?.bank.balance.side}
          subtitle={
            data
              ? data.bank.ledger_count === 0
                ? "No bank ledgers found"
                : `${data.bank.ledger_count} bank ${data.bank.ledger_count === 1 ? "account" : "accounts"}`
              : isOffline
                ? "Connector offline"
                : undefined
          }
        />
      </div>
      <p className="text-xs text-muted-foreground">
        {isOffline
          ? "Start your Tally connector and click Refresh to load live figures."
          : "Fetched in a single sequential pass (cached 60s) so Tally stays responsive. Sales & purchases cover the last 31 days; click any card for full reports."}
      </p>
    </section>
  );
}
