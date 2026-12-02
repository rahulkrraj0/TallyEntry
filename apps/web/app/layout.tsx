import type { Metadata, Viewport } from "next";
import type { ReactNode } from "react";

import { Providers } from "@/components/providers";
import { SITE_URL } from "@/lib/marketing-content";

import "@/styles/globals.css";

export const metadata: Metadata = {
  metadataBase: new URL(SITE_URL),
  title: { default: "TallyEntry", template: "%s · TallyEntry" },
  description: "TallyEntry is a browser-based accounting workspace for bank statement imports, ledger matching and Tally workflows.",
  applicationName: "TallyEntry",
  openGraph: {
    type: "website",
    siteName: "TallyEntry",
    locale: "en_IN",
  },
  robots: { index: false, follow: false },
};

export const viewport: Viewport = {
  themeColor: [
    { media: "(prefers-color-scheme: light)", color: "#f8fafc" },
    { media: "(prefers-color-scheme: dark)", color: "#0e1118" },
  ],
};

export default function RootLayout({ children }: { children: ReactNode }) {
  return (
    <html lang="en" suppressHydrationWarning>
      <body>
        <Providers>{children}</Providers>
      </body>
    </html>
  );
}
