import type { Metadata } from "next";

import { ConnectorsView } from "@/features/connectors/connectors-view";

export const metadata: Metadata = { title: "Tally connector" };

export default function ConnectorsPage() {
  return <ConnectorsView />;
}
