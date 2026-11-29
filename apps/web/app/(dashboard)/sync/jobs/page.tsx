import type { Metadata } from "next";

import { JobsView } from "@/features/sync/jobs-view";

export const metadata: Metadata = { title: "Jobs & activity" };

export default function JobsPage() {
  return <JobsView />;
}
