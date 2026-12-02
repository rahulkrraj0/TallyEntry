import { MarketingPage } from "@/components/marketing/marketing-page";
import { publicPages } from "@/lib/marketing-content";
import { marketingMetadata } from "@/lib/marketing-seo";

export const metadata = marketingMetadata(publicPages.about, "/about");

export default function AboutPage() {
  return <MarketingPage page={publicPages.about} />;
}
