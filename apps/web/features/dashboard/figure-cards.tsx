"use client";

import { useQuery, type UseQueryResult } from "@tanstack/react-query";
import { RefreshCw } from "lucide-react";
import Link from "next/link";
import { z } from "zod";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";
import { useActiveCompany } from "@/features/companies/company-selector";
import { useConnectors } from "@/features/connectors/api";
import { apiRequest } from "@/lib/api/client";
import { describeError } from "@/lib/api/errors";
import { shouldRetryQuery } from "@/lib/api/retry";
import { formatAmount, formatDate, formatRelative } from "@/lib/utils/format";

import { isPositiveDecimal, summarizeBooks, type BalanceSide } from "./summary-math";

const DASHBOARD_POLL_MS = 60_000;
const DASHBOARD_STALE_MS = 30_000;

const decimalSchema = z.string();

const balanceSchema = z.object({
  amount: decimalSchema,
  side: z.enum(["Dr", "Cr", ""]),
});

const registerSummarySchema = z.object({
  from_date: z.string(),
  to_date: z.string(),
  total_amount: decimalSchema,
  cancelled_count: z.number(),
  total: z.number(),
});

const outstandingSummarySchema = z.object({
  as_on: z.string().nullable(),
  parties: z.array(z.unknown()),
  total_due: decimalSchema,
  total_advance: decimalSchema,
  net_due: decimalSchema,
});

const booksSummarySchema = z.object({
  period: z.object({
    from_date: z.string().nullable(),
    to_date: z.string().nullable(),
  }),
  books: z.array(
    z.object({
      closing: balanceSchema,
      tally_closing: balanceSchema.nullable(),
      reconciles: z.boolean().nullable(),
    }),
  ),
});

interface SummaryCardProps {
  label: string;
  href: string;
  value?: string;
  side?: BalanceSide;
  subtitle?: string;
  badgeLabel?: string;
  badgeVariant?: "neutral" | "success" | "warning" | "destructive";
  loading?: boolean;
  errorText?: string;
  offline?: boolean;
}

function SummaryCard({
  label,
  href,
  value,
  side,
  subtitle,
  badgeLabel,
  badgeVariant = "neutral",
  loading,
  errorText,
  offline,
}: SummaryCardProps) {
  return (
    <Link href={href} className="group block rounded-lg focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring">
      <Card className="h-full transition-colors group-hover:border-primary/40">
        <CardContent className="space-y-2 p-5">
          <div className="flex items-center justify-between gap-2">
            <p className="text-xs font-medium text-muted-foreground">{label}</p>
            {badgeLabel ? (
              <Badge variant={badgeVariant}>{badgeLabel}</Badge>
            ) : errorText ? (
              <Badge variant="destructive">Error</Badge>
            ) : offline ? (
              <Badge variant="neutral">Offline</Badge>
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
              <p className="line-clamp-2 text-xs text-destructive">{errorText}</p>
            </>
          ) : offline ? (
            <>
              <p className="num text-2xl font-semibold text-muted-foreground/60" aria-label="Connector offline">
                —
              </p>
              <p className="text-xs text-muted-foreground">Connector offline</p>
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

function useReportQuery<T>(companyId: string | null, endpoint: string, schema: z.ZodType<T>, enabled: boolean) {
  return useQuery({
    queryKey: ["dashboard", companyId, endpoint],
    enabled: Boolean(companyId && enabled),
    staleTime: DASHBOARD_STALE_MS,
    refetchInterval: enabled ? DASHBOARD_POLL_MS : false,
    retry: (failureCount, error) => shouldRetryQuery(failureCount, error),
    queryFn: ({ signal }) => apiRequest(`/companies/${companyId}/reports/${endpoint}`, schema, { signal }),
  });
}

function registerSubtitle(data: z.infer<typeof registerSummarySchema>): string {
  const liveCount = Math.max(0, data.total - data.cancelled_count);
  const period = `${formatDate(data.from_date)} – ${formatDate(data.to_date)}`;
  const countLabel = `${liveCount} ${liveCount === 1 ? "voucher" : "vouchers"}`;
  if (data.cancelled_count > 0) {
    return `${period} · ${countLabel} (${data.cancelled_count} cancelled)`;
  }
  return `${period} · ${countLabel}`;
}

function outstandingSubtitle(data: z.infer<typeof outstandingSummarySchema>): string {
  const partyCount = data.parties.length;
  const partyLabel = `${partyCount} ${partyCount === 1 ? "party" : "parties"}`;
  if (isPositiveDecimal(data.total_advance)) {
    return `${partyLabel} · Adv: ₹ ${formatAmount(data.total_advance)}`;
  }
  return partyLabel;
}

function latestTimestamp(queries: Array<UseQueryResult<unknown>>): string | null {
  const timestamps = queries.map((q) => q.dataUpdatedAt).filter((ts) => ts > 0);
  if (timestamps.length === 0) return null;
  return new Date(Math.max(...timestamps)).toISOString();
}

export function FigureCards() {
  const { data: companies, active, isPending: companiesPending, isError: companiesError } = useActiveCompany();
  const connectorsQuery = useConnectors();

  const companyId = active?.id ?? null;
  const connector = active
    ? connectorsQuery.data?.find((c) => c.id === active.connector_id) ?? null
    : null;
  const connectorOnline = Boolean(connector && connector.online && !connector.revoked);
  const connectorReady = !connectorsQuery.isPending;
  const canFetch = Boolean(companyId && connectorOnline);
  const isOffline = Boolean(companyId && connectorReady && !connectorOnline);

  const salesQuery = useReportQuery(companyId, "sales-register?limit=1", registerSummarySchema, canFetch);
  const purchaseQuery = useReportQuery(companyId, "purchase-register?limit=1", registerSummarySchema, canFetch);
  const receivablesQuery = useReportQuery(companyId, "receivables", outstandingSummarySchema, canFetch);
  const payablesQuery = useReportQuery(companyId, "payables", outstandingSummarySchema, canFetch);
  const cashBookQuery = useReportQuery(companyId, "cash-book", booksSummarySchema, canFetch);
  const bankBookQuery = useReportQuery(companyId, "bank-book", booksSummarySchema, canFetch);

  const allQueries: Array<UseQueryResult<unknown>> = [
    salesQuery,
    purchaseQuery,
    receivablesQuery,
    payablesQuery,
    cashBookQuery,
    bankBookQuery,
  ];
  const anyFetching = allQueries.some((q) => q.isFetching) || connectorsQuery.isFetching;
  const updatedAt = latestTimestamp(allQueries);

  const handleRefresh = () => {
    void connectorsQuery.refetch();
    if (canFetch) {
      for (const query of allQueries) void query.refetch();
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
  const cashSummary = cashBookQuery.data ? summarizeBooks(cashBookQuery.data.books) : null;
  const bankSummary = bankBookQuery.data ? summarizeBooks(bankBookQuery.data.books) : null;

  return (
    <section aria-labelledby="figures-heading" className="space-y-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2">
          <h2 id="figures-heading" className="text-sm font-medium text-foreground">
            {active.display_name || active.name}
          </h2>
          {isOffline ? (
            <Badge variant="neutral">Connector offline</Badge>
          ) : updatedAt ? (
            <span className="text-xs text-muted-foreground">Updated {formatRelative(updatedAt)}</span>
          ) : null}
        </div>
        <Button type="button" variant="outline" size="sm" onClick={handleRefresh} disabled={anyFetching}>
          <RefreshCw className={`h-3.5 w-3.5 ${anyFetching ? "animate-spin" : ""}`} />
          Refresh
        </Button>
      </div>

      <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-3">
        <SummaryCard
          label="Total Sales"
          href="/reports/sales-register"
          loading={waitingForConnector || (canFetch && salesQuery.isPending)}
          offline={isOffline}
          errorText={salesQuery.isError ? describeError(salesQuery.error) : undefined}
          value={salesQuery.data ? formatAmount(salesQuery.data.total_amount) : undefined}
          subtitle={salesQuery.data ? registerSubtitle(salesQuery.data) : undefined}
        />
        <SummaryCard
          label="Total Purchases"
          href="/reports/purchase-register"
          loading={waitingForConnector || (canFetch && purchaseQuery.isPending)}
          offline={isOffline}
          errorText={purchaseQuery.isError ? describeError(purchaseQuery.error) : undefined}
          value={purchaseQuery.data ? formatAmount(purchaseQuery.data.total_amount) : undefined}
          subtitle={purchaseQuery.data ? registerSubtitle(purchaseQuery.data) : undefined}
        />
        <SummaryCard
          label="Receivables"
          href="/reports/receivables"
          loading={waitingForConnector || (canFetch && receivablesQuery.isPending)}
          offline={isOffline}
          errorText={receivablesQuery.isError ? describeError(receivablesQuery.error) : undefined}
          value={receivablesQuery.data ? formatAmount(receivablesQuery.data.total_due) : undefined}
          subtitle={receivablesQuery.data ? outstandingSubtitle(receivablesQuery.data) : undefined}
        />
        <SummaryCard
          label="Payables"
          href="/reports/payables"
          loading={waitingForConnector || (canFetch && payablesQuery.isPending)}
          offline={isOffline}
          errorText={payablesQuery.isError ? describeError(payablesQuery.error) : undefined}
          value={payablesQuery.data ? formatAmount(payablesQuery.data.total_due) : undefined}
          subtitle={payablesQuery.data ? outstandingSubtitle(payablesQuery.data) : undefined}
        />
        <SummaryCard
          label="Cash Balance"
          href="/reports/cash-book"
          loading={waitingForConnector || (canFetch && cashBookQuery.isPending)}
          offline={isOffline}
          errorText={cashBookQuery.isError ? describeError(cashBookQuery.error) : undefined}
          value={cashSummary ? formatAmount(cashSummary.total.amount) : undefined}
          side={cashSummary?.total.side}
          badgeLabel={cashSummary?.hasMismatch ? "Check Tally" : undefined}
          badgeVariant={cashSummary?.hasMismatch ? "warning" : undefined}
          subtitle={
            cashSummary
              ? cashSummary.ledgerCount === 0
                ? "No cash ledgers found"
                : `${cashSummary.ledgerCount} cash ${cashSummary.ledgerCount === 1 ? "ledger" : "ledgers"}${
                    cashSummary.hasMismatch ? " · Tally closing differs" : ""
                  }`
              : undefined
          }
        />
        <SummaryCard
          label="Bank Balance"
          href="/reports/bank-book"
          loading={waitingForConnector || (canFetch && bankBookQuery.isPending)}
          offline={isOffline}
          errorText={bankBookQuery.isError ? describeError(bankBookQuery.error) : undefined}
          value={bankSummary ? formatAmount(bankSummary.total.amount) : undefined}
          side={bankSummary?.total.side}
          badgeLabel={bankSummary?.hasMismatch ? "Check Tally" : undefined}
          badgeVariant={bankSummary?.hasMismatch ? "warning" : undefined}
          subtitle={
            bankSummary
              ? bankSummary.ledgerCount === 0
                ? "No bank ledgers found"
                : `${bankSummary.ledgerCount} bank ${bankSummary.ledgerCount === 1 ? "account" : "accounts"}${
                    bankSummary.hasMismatch ? " · Tally closing differs" : ""
                  }`
              : undefined
          }
        />
      </div>
      <p className="text-xs text-muted-foreground">
        {isOffline
          ? "Start your Tally connector to refresh live figures automatically."
          : "Live totals directly from Tally (refreshes every 60 seconds). Sales & purchases default to the last 31 days; click any card for full reports."}
      </p>
    </section>
  );
}
