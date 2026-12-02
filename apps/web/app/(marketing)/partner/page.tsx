import { MarketingPage } from "@/components/marketing/marketing-page";
import { publicPages } from "@/lib/marketing-content";
import { marketingMetadata } from "@/lib/marketing-seo";

export const metadata = marketingMetadata(publicPages.partner, "/partner");

export default function PartnerPage() {
  return <MarketingPage page={publicPages.partner} />;
}
