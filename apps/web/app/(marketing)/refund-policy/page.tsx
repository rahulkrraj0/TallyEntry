import { MarketingPage } from "@/components/marketing/marketing-page";
import { marketingMetadata } from "@/lib/marketing-seo";
import { policyPages } from "@/lib/marketing-content";

export const metadata = marketingMetadata(policyPages["refund-policy"], "/refund-policy", false);

export default function RefundPage() {
  return <MarketingPage page={policyPages["refund-policy"]} />;
}
