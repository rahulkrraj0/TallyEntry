import type { Metadata } from "next";
import type { ReactNode } from "react";

import { MarketingStructuredData } from "@/components/marketing/marketing-page";
import { SITE_URL } from "@/lib/marketing-content";

export const metadata: Metadata = {
  metadataBase: new URL(SITE_URL),
  robots: { index: true, follow: true },
  openGraph: {
    type: "website",
    siteName: "TallyEntry",
    locale: "en_IN",
  },
};

export default function MarketingLayout({ children }: { children: ReactNode }) {
  return (
    <>
      <MarketingStructuredData />
      {children}
    </>
  );
}
