import type { Metadata } from "next";

import { SecurityView } from "@/features/auth/security-view";

export const metadata: Metadata = { title: "Security" };

export default function SecurityPage() {
  return <SecurityView />;
}
