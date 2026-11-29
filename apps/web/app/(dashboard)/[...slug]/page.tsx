import type { Metadata } from "next";
import { notFound } from "next/navigation";

import { PlannedFeature, UnavailableFeature } from "@/components/feedback/unavailable-feature";
import { PageHeader } from "@/components/layout/page-header";
import { findNavItem } from "@/components/navigation/nav-config";
import { LiveDataView } from "@/features/accounting/live-data-view";
import { AuditLogsView } from "@/features/audit/audit-logs-view";
import { DocumentCenterView } from "@/features/documents/document-center-view";
import { GSTDemoXMLView } from "@/features/gst/gst-demo-xml-view";

type Params = Promise<{ slug: string[] }>;
type SearchParams = Promise<{ ledger?: string | string[] }>;

function resolve(slug: string[]) {
  return findNavItem(`/${slug.join("/")}`);
}

export async function generateMetadata({ params }: { params: Params }): Promise<Metadata> {
  const { slug } = await params;
  const item = resolve(slug);
  return { title: item?.label ?? "Not found" };
}

/**
 * Fallback for every sidebar route that has no dedicated screen yet.
 * Unknown paths 404. Dedicated pages (e.g. /dashboard) take precedence over this catch-all.
 */
export default async function ModulePage({ params, searchParams }: { params: Params; searchParams: SearchParams }) {
  const [{ slug }, query] = await Promise.all([params, searchParams]);
  const item = resolve(slug);
  if (!item) notFound();

  return (
    <>
      <PageHeader title={item.label} />
      {slug.join("/") === "documents/gst-xml" ? (
        <GSTDemoXMLView />
      ) : item.availability === "supported" && item.phase === 4 ? (
        <LiveDataView
          path={`/${slug.join("/")}`}
          title={item.label}
          initialSearch={slug.join("/") === "reports/ledger" && typeof query.ledger === "string" ? query.ledger : ""}
        />
      ) : item.phase === 6 && (item.availability === "supported" || item.availability === "partial") ? (
        <DocumentCenterView path={`/${slug.join("/")}`} />
      ) : item.availability === "supported" && item.phase === 7 ? (
        <AuditLogsView />
      ) : item.availability === "unsupported" ? (
        <UnavailableFeature title={item.label} missing={item.missing ?? "backend endpoints"} />
      ) : (
        <PlannedFeature title={item.label} phase={item.phase ?? 2} />
      )}
    </>
  );
}
