import type { Metadata } from "next";

import { SITE_URL, type MarketingPageData } from "./marketing-content";

export function marketingMetadata(page: MarketingPageData, path: string, indexable = true): Metadata {
  const canonical = `${SITE_URL}${path}`;
  const keywords = [
    "Tally accounting software",
    "TallyEntry",
    ...page.title.toLocaleLowerCase().split(/\s+/).filter((word) => word.length > 3),
  ];

  return {
    title: page.metaTitle,
    description: page.description,
    keywords,
    alternates: { canonical },
    robots: { index: indexable, follow: true },
    openGraph: {
      type: "website",
      url: canonical,
      siteName: "TallyEntry",
      title: page.metaTitle,
      description: page.description,
      locale: "en_IN",
    },
    twitter: {
      card: "summary",
      title: page.metaTitle,
      description: page.description,
    },
  };
}
