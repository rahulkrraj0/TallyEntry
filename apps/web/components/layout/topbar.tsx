"use client";

import { Bell, Menu, PanelLeftClose, PanelLeftOpen, Search } from "lucide-react";

import { CompanySelector, FinancialYearChip } from "@/features/companies/company-selector";
import { ConnectorStatusPill } from "@/features/connectors/connector-status-pill";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { useUiStore } from "@/stores/ui-store";

import { UserMenu } from "./user-menu";

export function Topbar() {
  const collapsed = useUiStore((s) => s.sidebarCollapsed);
  const toggleSidebar = useUiStore((s) => s.toggleSidebar);
  const setMobileNavOpen = useUiStore((s) => s.setMobileNavOpen);

  return (
    <header className="no-print sticky top-0 z-30 flex h-14 items-center gap-2 border-b bg-surface/90 px-3 backdrop-blur sm:px-5">
      <Button variant="ghost" size="icon" className="lg:hidden" aria-label="Open navigation" onClick={() => setMobileNavOpen(true)}>
        <Menu />
      </Button>
      <Button
        variant="ghost"
        size="icon"
        className="hidden lg:inline-flex"
        aria-label={collapsed ? "Expand sidebar" : "Collapse sidebar"}
        onClick={toggleSidebar}
      >
        {collapsed ? <PanelLeftOpen /> : <PanelLeftClose />}
      </Button>

      <CompanySelector />
      <FinancialYearChip />

      <div className="relative ml-auto hidden w-full max-w-xs md:block">
        <Search aria-hidden className="pointer-events-none absolute left-2.5 top-2.5 size-4 text-muted-foreground" />
        {/* Global search has no backend contract yet, so it is shown disabled instead of pretending to work. */}
        <Input disabled aria-label="Global search (unavailable)" placeholder="Search (not available yet)" className="pl-8" />
      </div>

      <div className="ml-auto flex items-center gap-1 md:ml-0">
        <ConnectorStatusPill />
        <Button variant="ghost" size="icon" disabled aria-label="Notifications (unavailable)" title="Notifications are not available yet">
          <Bell />
        </Button>
        <UserMenu />
      </div>
    </header>
  );
}
