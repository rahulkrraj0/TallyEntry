"use client";

import { CreditCard, Moon, Sparkles, Sun, UserRound } from "lucide-react";
import { useTheme } from "next-themes";
import { useRouter } from "next/navigation";

import { Button } from "@/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { useLogout, useSession, useSwitchOrganization } from "@/features/auth/api";

export function UserMenu() {
  const { resolvedTheme, setTheme } = useTheme();
  const router = useRouter();
  const { data: session } = useSession();
  const logout = useLogout();
  const switchOrg = useSwitchOrganization();
  const dark = resolvedTheme === "dark";

  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <Button variant="ghost" size="icon" aria-label="Account menu">
          <UserRound />
        </Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="end">
        {session ? (
          <>
            <div className="px-2 py-1.5">
              <p className="truncate text-sm font-medium">{session.user.full_name}</p>
              <p className="truncate text-xs text-muted-foreground">{session.user.email}</p>
            </div>
            <DropdownMenuSeparator />
            <DropdownMenuLabel>Organization</DropdownMenuLabel>
            {session.organizations.map((org) => (
              <DropdownMenuItem
                key={org.id}
                selected={org.id === session.organization.id}
                disabled={switchOrg.isPending}
                onSelect={() => {
                  if (org.id !== session.organization.id) switchOrg.mutate(org.id, { onSuccess: () => router.refresh() });
                }}
              >
                <span className="block truncate">{org.name}</span>
                <span className="block text-xs capitalize text-muted-foreground">{org.role}</span>
              </DropdownMenuItem>
            ))}
            <DropdownMenuSeparator />
            <DropdownMenuItem onSelect={() => router.push("/subscription")}>
              <span className="flex items-center gap-2">
                <CreditCard className="size-4" />
                Subscription
              </span>
            </DropdownMenuItem>
            <DropdownMenuItem onSelect={() => router.push("/settings/ai")}>
              <span className="flex items-center gap-2">
                <Sparkles className="size-4" />
                AI &amp; Credits
              </span>
            </DropdownMenuItem>
            <DropdownMenuSeparator />
          </>
        ) : null}
        <DropdownMenuItem onSelect={() => setTheme(dark ? "light" : "dark")}>
          <span className="flex items-center gap-2">
            {dark ? <Sun className="size-4" /> : <Moon className="size-4" />}
            {dark ? "Switch to light mode" : "Switch to dark mode"}
          </span>
        </DropdownMenuItem>
        <DropdownMenuItem
          disabled={logout.isPending}
          onSelect={() => logout.mutate(undefined, { onSettled: () => router.replace("/login") })}
        >
          Sign out
        </DropdownMenuItem>
      </DropdownMenuContent>
    </DropdownMenu>
  );
}
