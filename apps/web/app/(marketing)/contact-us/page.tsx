import { MarketingPage } from "@/components/marketing/marketing-page";
import { publicPages } from "@/lib/marketing-content";
import { marketingMetadata } from "@/lib/marketing-seo";

export const metadata = marketingMetadata(publicPages["contact-us"], "/contact-us");

export default function ContactPage() {
  return <MarketingPage page={publicPages["contact-us"]} />;
}
