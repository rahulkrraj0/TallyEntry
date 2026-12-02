import type { Metadata } from "next";
import Link from "next/link";

import { MarketingFooter, MarketingHeader } from "@/components/marketing/marketing-page";
import { featurePages, SITE_URL } from "@/lib/marketing-content";

export const metadata: Metadata = {
  title: "TallyEntry Features: Bank Imports and Accounting Workflows",
  description: "Explore TallyEntry features for bank statement imports, ledger matching, Tally vouchers and accounting document workflows.",
  keywords: ["Tally software features", "Tally bank statement import", "Tally accounting workflows", "TallyEntry features"],
  alternates: { canonical: `${SITE_URL}/features` },
  robots: { index: true, follow: true },
  openGraph: {
    type: "website",
    siteName: "TallyEntry",
    title: "TallyEntry Features for Tally Accounting",
    description: "Explore available TallyEntry workflows and their current feature status.",
    url: `${SITE_URL}/features`,
  },
};

export default function FeaturesPage() {
  return (
    <>
      <MarketingHeader />
      <main className="min-h-[65vh] bg-white px-5 py-16 text-slate-950 sm:px-8 sm:py-24">
        <div className="mx-auto max-w-6xl">
          <span className="text-xs font-bold uppercase tracking-[0.16em] text-violet-700">TallyEntry features</span>
          <h1 className="mt-4 max-w-4xl text-4xl font-extrabold tracking-[-0.055em] sm:text-6xl">Accounting workflows connected to Tally</h1>
          <p className="mt-6 max-w-3xl text-base leading-7 text-slate-600 sm:text-lg sm:leading-8">Explore available TallyEntry workflows. Feature pages describe what is currently ready, partially available or still in progress.</p>
          <div className="mt-10 grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
            {Object.entries(featurePages).map(([slug, feature]) => (
              <Link key={slug} href={`/features/${slug}`} className="rounded-2xl border border-slate-200 p-6 transition hover:-translate-y-0.5 hover:border-violet-300 hover:shadow-lg hover:shadow-violet-950/5">
                <span className="text-[10px] font-bold uppercase tracking-wider text-violet-700">{feature.eyebrow}</span>
                <h2 className="mt-3 text-lg font-bold tracking-tight">{feature.title}</h2>
                <p className="mt-2 text-sm leading-6 text-slate-600">{feature.description}</p>
                <span className="mt-4 inline-flex items-center gap-2 text-xs font-bold text-violet-700">Learn more <span aria-hidden="true">→</span></span>
              </Link>
            ))}
          </div>
        </div>
      </main>
      <MarketingFooter />
    </>
  );
}
