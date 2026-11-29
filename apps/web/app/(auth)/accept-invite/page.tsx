import type { Metadata } from "next";

import { AcceptInviteView } from "@/features/auth/accept-invite-view";

export const metadata: Metadata = { title: "Accept invitation", referrer: "no-referrer" };

export default async function AcceptInvitePage({ searchParams }: { searchParams: Promise<{ token?: string | string[] }> }) {
  const { token } = await searchParams;
  return <AcceptInviteView token={typeof token === "string" && token ? token : null} />;
}
