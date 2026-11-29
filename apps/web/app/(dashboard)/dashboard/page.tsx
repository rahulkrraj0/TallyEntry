import type { Metadata } from "next";

import { PageHeader } from "@/components/layout/page-header";
import { DashboardCharts } from "@/features/dashboard/dashboard-charts";
import { ConnectorStatusCard } from "@/features/dashboard/connector-status-card";
import { FigureCards } from "@/features/dashboard/figure-cards";
import { JobsCard } from "@/features/dashboard/jobs-card";

export const metadata: Metadata = { title: "Dashboard" };

export default function DashboardPage() {
  return (
    <>
      <PageHeader
        title="Dashboard"
        description="Live accounting trends, connector health, and recent operations from your selected Tally company."
      />
      <div className="space-y-6">
        <FigureCards />
        <div className="grid gap-4 lg:grid-cols-2">
          <ConnectorStatusCard />
          <JobsCard />
        </div>
        <DashboardCharts />
      </div>
    </>
  );
}
