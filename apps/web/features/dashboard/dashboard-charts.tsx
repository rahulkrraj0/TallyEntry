"use client";

import { useQuery } from "@tanstack/react-query";
import type { ReactNode } from "react";
import { Bar, BarChart, CartesianGrid, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { z } from "zod";

import { EmptyState } from "@/components/feedback/empty-state";
import { ErrorState } from "@/components/feedback/error-state";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";
import { useActiveCompany } from "@/features/companies/company-selector";
import { apiRequest } from "@/lib/api/client";
import { queryKeys } from "@/lib/api/query-keys";
import { formatAmount } from "@/lib/utils/amount";

const monthSchema = z.object({ month: z.string(), count: z.number(), amount: z.string() });
const registerSchema = z.object({ monthly: z.array(monthSchema) });
const bookLineSchema = z.object({ date: z.string().nullable(), debit: z.string(), credit: z.string() });
const bookSchema = z.object({ books: z.array(z.object({ lines: z.array(bookLineSchema) })) });

type DashboardReports = {
  sales: z.infer<typeof registerSchema>;
  purchases: z.infer<typeof registerSchema>;
  cash: z.infer<typeof bookSchema>;
  bank: z.infer<typeof bookSchema>;
};

type ChartMonth = {
  month: string;
  label: string;
  sales: number;
  purchases: number;
  inflows: number;
  outflows: number;
};

const currency = new Intl.NumberFormat("en-IN", {
  maximumFractionDigits: 0,
  notation: "compact",
});

function period() {
  const end = new Date();
  const firstMonth = new Date(end.getFullYear(), end.getMonth() - 11, 1);
  return {
    from: `${firstMonth.getFullYear()}-${String(firstMonth.getMonth() + 1).padStart(2, "0")}-01`,
    to: `${end.getFullYear()}-${String(end.getMonth() + 1).padStart(2, "0")}-${String(end.getDate()).padStart(2, "0")}`,
  };
}

function amountParams(from: string, to: string) {
  const params = new URLSearchParams({ from, to });
  return params.toString();
}

function loadReports(companyId: string, from: string, to: string, signal?: AbortSignal): Promise<DashboardReports> {
  const query = amountParams(from, to);
  const base = `/companies/${companyId}/reports`;
  return Promise.all([
    apiRequest(`${base}/sales-register?${query}`, registerSchema, { signal }),
    apiRequest(`${base}/purchase-register?${query}`, registerSchema, { signal }),
    apiRequest(`${base}/cash-book?${query}`, bookSchema, { signal }),
    apiRequest(`${base}/bank-book?${query}`, bookSchema, { signal }),
  ]).then(([sales, purchases, cash, bank]) => ({ sales, purchases, cash, bank }));
}

function buildMonths(data: DashboardReports): ChartMonth[] {
  const now = new Date();
  const months = new Map<string, ChartMonth>();
  for (let offset = 11; offset >= 0; offset -= 1) {
    const date = new Date(now.getFullYear(), now.getMonth() - offset, 1);
    const key = `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, "0")}`;
    months.set(key, {
      month: key,
      label: date.toLocaleDateString(undefined, { month: "short" }),
      sales: 0,
      purchases: 0,
      inflows: 0,
      outflows: 0,
    });
  }

  for (const item of data.sales.monthly) {
    const month = months.get(item.month);
    if (month) month.sales = Number(item.amount);
  }
  for (const item of data.purchases.monthly) {
    const month = months.get(item.month);
    if (month) month.purchases = Number(item.amount);
  }
  for (const book of [...data.cash.books, ...data.bank.books]) {
    for (const line of book.lines) {
      if (!line.date) continue;
      const month = months.get(line.date.slice(0, 7));
      if (!month) continue;
      month.inflows += Number(line.debit);
      month.outflows += Number(line.credit);
    }
  }
  return [...months.values()];
}

function ChartCard({
  title,
  description,
  children,
}: {
  title: string;
  description: string;
  children: ReactNode;
}) {
  return (
    <Card>
      <CardHeader>
        <CardTitle>{title}</CardTitle>
        <CardDescription>{description}</CardDescription>
      </CardHeader>
      <CardContent>{children}</CardContent>
    </Card>
  );
}

function MoneyTooltip({ active, payload, label }: { active?: boolean; payload?: Array<{ name: string; value: number; color: string }>; label?: string }) {
  if (!active || !payload?.length) return null;
  return (
    <div className="rounded-md border bg-popover px-3 py-2 text-xs text-popover-foreground shadow-pop">
      <p className="mb-1 font-medium">{label}</p>
      {payload.map((item) => (
        <p key={item.name} style={{ color: item.color }}>
          {item.name}: {formatAmount(String(Math.round(item.value)))}
        </p>
      ))}
    </div>
  );
}

export function DashboardCharts() {
  const { active, isPending: companiesPending, isError: companiesError } = useActiveCompany();
  const dates = period();
  const reports = useQuery({
    queryKey: queryKeys.dashboardReports(active?.id ?? "none", dates.from, dates.to),
    enabled: Boolean(active),
    staleTime: 60_000,
    queryFn: ({ signal }) => loadReports(active!.id, dates.from, dates.to, signal),
  });

  if (companiesPending) {
    return <div className="grid gap-4 lg:grid-cols-2">{Array.from({ length: 4 }, (_, index) => <Skeleton key={index} className="h-72" />)}</div>;
  }
  if (companiesError || !active) {
    return <EmptyState title="Choose a company to see charts" description="Select a company connected to Tally to load its reports." />;
  }
  if (reports.isPending) {
    return <div className="grid gap-4 lg:grid-cols-2">{Array.from({ length: 4 }, (_, index) => <Skeleton key={index} className="h-72" />)}</div>;
  }
  if (reports.isError) {
    return <ErrorState error={reports.error} onRetry={() => void reports.refetch()} />;
  }

  const data = buildMonths(reports.data);
  const hasData = data.some((month) => month.sales || month.purchases || month.inflows || month.outflows);
  if (!hasData) {
    return <EmptyState title="No chart data for the last 12 months" description="Once this company has sales, purchases, or cash and bank transactions in Tally, they will appear here." />;
  }

  return (
    <section aria-label="Accounting charts" className="space-y-3">
      <h2 className="text-sm font-semibold">Accounting trends · Last 12 months</h2>
      <div className="grid gap-4 lg:grid-cols-2">
        <ChartCard title="Sales vs Purchases" description="Monthly voucher totals reported by Tally. Purchases are not all expenses.">
          <div className="h-64">
            <ResponsiveContainer width="100%" height="100%">
              <BarChart data={data} margin={{ top: 8, right: 8, left: 0, bottom: 0 }}>
                <CartesianGrid strokeDasharray="3 3" vertical={false} />
                <XAxis dataKey="label" tickLine={false} axisLine={false} />
                <YAxis tickFormatter={(value: number) => currency.format(value)} tickLine={false} axisLine={false} width={52} />
                <Tooltip content={<MoneyTooltip />} />
                <Bar dataKey="sales" name="Sales" fill="#2563eb" radius={[3, 3, 0, 0]} />
                <Bar dataKey="purchases" name="Purchases" fill="#f97316" radius={[3, 3, 0, 0]} />
              </BarChart>
            </ResponsiveContainer>
          </div>
        </ChartCard>

        <ChartCard title="Monthly Sales" description="Sales register totals by month.">
          <div className="h-64">
            <ResponsiveContainer width="100%" height="100%">
              <LineChart data={data} margin={{ top: 8, right: 8, left: 0, bottom: 0 }}>
                <CartesianGrid strokeDasharray="3 3" vertical={false} />
                <XAxis dataKey="label" tickLine={false} axisLine={false} />
                <YAxis tickFormatter={(value: number) => currency.format(value)} tickLine={false} axisLine={false} width={52} />
                <Tooltip content={<MoneyTooltip />} />
                <Line type="monotone" dataKey="sales" name="Sales" stroke="#2563eb" strokeWidth={2} dot={false} />
              </LineChart>
            </ResponsiveContainer>
          </div>
        </ChartCard>

        <ChartCard title="Purchase Trends" description="Purchase register totals by month.">
          <div className="h-64">
            <ResponsiveContainer width="100%" height="100%">
              <LineChart data={data} margin={{ top: 8, right: 8, left: 0, bottom: 0 }}>
                <CartesianGrid strokeDasharray="3 3" vertical={false} />
                <XAxis dataKey="label" tickLine={false} axisLine={false} />
                <YAxis tickFormatter={(value: number) => currency.format(value)} tickLine={false} axisLine={false} width={52} />
                <Tooltip content={<MoneyTooltip />} />
                <Line type="monotone" dataKey="purchases" name="Purchases" stroke="#f97316" strokeWidth={2} dot={false} />
              </LineChart>
            </ResponsiveContainer>
          </div>
        </ChartCard>

        <ChartCard title="Cash Flow" description="Monthly cash and bank inflows and outflows from Tally.">
          <div className="h-64">
            <ResponsiveContainer width="100%" height="100%">
              <BarChart data={data} margin={{ top: 8, right: 8, left: 0, bottom: 0 }}>
                <CartesianGrid strokeDasharray="3 3" vertical={false} />
                <XAxis dataKey="label" tickLine={false} axisLine={false} />
                <YAxis tickFormatter={(value: number) => currency.format(value)} tickLine={false} axisLine={false} width={52} />
                <Tooltip content={<MoneyTooltip />} />
                <Bar dataKey="inflows" name="Inflows" fill="#059669" radius={[3, 3, 0, 0]} />
                <Bar dataKey="outflows" name="Outflows" fill="#dc2626" radius={[3, 3, 0, 0]} />
              </BarChart>
            </ResponsiveContainer>
          </div>
          <p className="mt-2 text-[11px] text-muted-foreground">Internal transfers between cash and bank accounts are included in both totals.</p>
        </ChartCard>
      </div>
    </section>
  );
}
