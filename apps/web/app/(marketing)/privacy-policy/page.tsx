import { MarketingPage } from "@/components/marketing/marketing-page";
import { marketingMetadata } from "@/lib/marketing-seo";
import { policyPages } from "@/lib/marketing-content";

export const metadata = marketingMetadata(policyPages["privacy-policy"], "/privacy-policy", false);

export default function PrivacyPage() {
  return <MarketingPage page={policyPages["privacy-policy"]} />;
}
