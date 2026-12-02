import { notFound } from "next/navigation";

import { MarketingPage } from "@/components/marketing/marketing-page";
import { findMarketingPage, resourcePages } from "@/lib/marketing-content";
import { marketingMetadata } from "@/lib/marketing-seo";

export function generateStaticParams() {
  return Object.keys(resourcePages).map((slug) => ({ slug }));
}

export async function generateMetadata({ params }: { params: Promise<{ slug: string }> }) {
  const { slug } = await params;
  const page = findMarketingPage(resourcePages, slug);
  return page ? marketingMetadata(page, `/resources/${slug}`) : {};
}

export default async function ResourcePage({ params }: { params: Promise<{ slug: string }> }) {
  const { slug } = await params;
  const page = findMarketingPage(resourcePages, slug);
  if (!page) notFound();

  return <MarketingPage page={page} />;
}
