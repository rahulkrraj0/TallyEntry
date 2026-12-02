import { notFound } from "next/navigation";

import { MarketingPage } from "@/components/marketing/marketing-page";
import { featurePages, findMarketingPage } from "@/lib/marketing-content";
import { marketingMetadata } from "@/lib/marketing-seo";

export function generateStaticParams() {
  return Object.keys(featurePages).map((slug) => ({ slug }));
}

export async function generateMetadata({ params }: { params: Promise<{ slug: string }> }) {
  const { slug } = await params;
  const page = findMarketingPage(featurePages, slug);
  return page ? marketingMetadata(page, `/features/${slug}`) : {};
}

export default async function FeaturePage({ params }: { params: Promise<{ slug: string }> }) {
  const { slug } = await params;
  const page = findMarketingPage(featurePages, slug);
  if (!page) notFound();

  return <MarketingPage page={page} />;
}
