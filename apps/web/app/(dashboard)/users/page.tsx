import type { Metadata } from "next";

import { TeamView } from "@/features/team/team-view";

export const metadata: Metadata = { title: "Users & permissions" };

export default function UsersPage() {
  return <TeamView />;
}
