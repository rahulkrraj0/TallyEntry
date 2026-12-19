import { notFound } from "next/navigation";

import { PlatformAdminView, type PlatformAdminSection } from "@/features/billing/platform-admin-view";

type Params = Promise<{ section: string }>;

const SECTIONS: Record<string, PlatformAdminSection | undefined> = {
  organizations: "organizations",
  payments: "payments",
  "import-reviews": "import-reviews",
  "unsupported-files": "unsupported-files",
  ai: "ai",
  referrals: "referrals",
  audit: "audit",
  database: "database",
};

export default async function PlatformAdminSectionPage({ params }: { params: Params }) {
  const { section: slug } = await params;
  const section = SECTIONS[slug];
  if (!section) notFound();

  return <PlatformAdminView section={section} />;
}
