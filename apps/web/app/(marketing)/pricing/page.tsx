import { MarketingPage } from "@/components/marketing/marketing-page";
import { publicPages } from "@/lib/marketing-content";
import { marketingMetadata } from "@/lib/marketing-seo";

export const metadata = marketingMetadata(publicPages.pricing, "/pricing");

export default function PricingPage() {
  return <MarketingPage page={publicPages.pricing} />;
}
