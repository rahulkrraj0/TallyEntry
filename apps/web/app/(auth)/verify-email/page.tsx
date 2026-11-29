import type { Metadata } from "next";

import { VerifyEmailView } from "@/features/auth/verify-email-view";

export const metadata: Metadata = { title: "Verify email", referrer: "no-referrer" };

export default async function VerifyEmailPage({ searchParams }: { searchParams: Promise<{ token?: string | string[] }> }) {
  const { token } = await searchParams;
  return <VerifyEmailView token={typeof token === "string" && token ? token : null} />;
}
