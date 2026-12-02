import { MarketingPage } from "@/components/marketing/marketing-page";
import { marketingMetadata } from "@/lib/marketing-seo";
import { policyPages } from "@/lib/marketing-content";

export const metadata = marketingMetadata(policyPages["terms-and-conditions"], "/terms-and-conditions", false);

export default function TermsPage() {
  return <MarketingPage page={policyPages["terms-and-conditions"]} />;
}
