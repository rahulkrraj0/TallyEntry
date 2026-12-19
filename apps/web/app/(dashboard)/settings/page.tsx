import type { Metadata } from "next";
import Link from "next/link";
import { ShieldCheck, Sparkles, UserRound, Users } from "lucide-react";

import { PageHeader } from "@/components/layout/page-header";
import { Card, CardContent } from "@/components/ui/card";

export const metadata: Metadata = { title: "Settings" };

const LINKS = [
  { href: "/settings/profile", title: "My profile", text: "Update your name and mobile number.", Icon: UserRound },
  { href: "/settings/security", title: "Security", text: "Two-step verification and recovery codes.", Icon: ShieldCheck },
  { href: "/settings/ai", title: "AI & Credits", text: "OpenRouter fallback API keys, starter credits, wallet & recharges.", Icon: Sparkles },
  { href: "/users", title: "Users & permissions", text: "Invite people and manage roles.", Icon: Users },
];

export default function SettingsPage() {
  return (
    <>
      <PageHeader title="Settings" description="Organization-wide settings are not available yet. Account security and team access are below." />
      <div className="grid gap-3 sm:grid-cols-2">
        {LINKS.map(({ href, title, text, Icon }) => (
          <Link key={href} href={href} className="rounded-lg">
            <Card className="h-full transition-colors hover:bg-muted/40">
              <CardContent className="flex gap-3 p-5">
                <Icon className="mt-0.5 size-5 text-primary" aria-hidden />
                <div>
                  <p className="text-sm font-semibold">{title}</p>
                  <p className="text-xs text-muted-foreground">{text}</p>
                </div>
              </CardContent>
            </Card>
          </Link>
        ))}
      </div>
    </>
  );
}
