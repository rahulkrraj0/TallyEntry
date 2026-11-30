"use client";

import { ChevronDown, ChevronRight, Star, X } from "lucide-react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { useEffect } from "react";

import { Logo } from "@/components/layout/logo";
import { Button } from "@/components/ui/button";
import { useSession } from "@/features/auth/api";
import { cn } from "@/lib/utils/cn";
import { useFavoriteStore } from "@/stores/favorite-store";
import { useUiStore } from "@/stores/ui-store";

import { favoriteNavItems, isActivePath, NAV_SECTIONS, type NavItem } from "./nav-config";
import { NAV_ICONS } from "./nav-icons";

function NavLink({
  item,
  collapsed,
  pathname,
  favorite,
  onToggleFavorite,
}: {
  item: NavItem;
  collapsed: boolean;
  pathname: string;
  favorite: boolean;
  onToggleFavorite: (href: string) => void;
}) {
  const Icon = NAV_ICONS[item.icon];
  const active = isActivePath(pathname, item.href);
  const unsupported = item.availability === "unsupported";

  return (
    <li className="group/nav-item flex items-center gap-0.5">
      <Link
        href={item.href}
        aria-current={active ? "page" : undefined}
        title={collapsed ? item.label : unsupported ? `${item.label}: not available yet` : undefined}
        className={cn(
          "group relative flex h-10 min-w-0 flex-1 items-center gap-3 rounded-lg px-3 text-[13px] font-medium transition-all",
          collapsed && "justify-center px-0",
          active
            ? "bg-surface text-foreground shadow-card ring-1 ring-border/70"
            : unsupported
              ? "text-muted-foreground/80 hover:bg-muted/70"
              : "text-foreground/80 hover:bg-muted/70 hover:text-foreground",
        )}
      >
        {active ? <span aria-hidden className="absolute -left-0.5 h-5 w-1 rounded-full bg-primary" /> : null}
        <Icon className={cn("size-[17px] shrink-0", active && "text-primary")} aria-hidden />
        {collapsed ? <span className="sr-only">{item.label}</span> : <span className="truncate">{item.label}</span>}
        {!collapsed && unsupported ? (
          <span className="ml-auto rounded bg-muted px-1.5 text-[10px] font-medium uppercase tracking-wide text-muted-foreground">
            N/A
          </span>
        ) : null}
      </Link>
      {collapsed ? null : (
        <Button
          type="button"
          variant="ghost"
          size="icon"
          aria-label={`${favorite ? "Remove from" : "Add to"} favorites: ${item.label}`}
          aria-pressed={favorite}
          title={favorite ? "Remove from favorites" : "Add to favorites"}
          className="size-8 shrink-0 text-muted-foreground opacity-0 transition-opacity group-hover/nav-item:opacity-100 focus-visible:opacity-100"
          onClick={() => onToggleFavorite(item.href)}
        >
          <Star className={cn("size-3.5", favorite && "fill-current text-primary")} aria-hidden />
        </Button>
      )}
    </li>
  );
}

function NavList({ collapsed }: { collapsed: boolean }) {
  const pathname = usePathname();
  const hrefs = useFavoriteStore((state) => state.hrefs);
  const openSection = useFavoriteStore((state) => state.openSection);
  const toggleFavorite = useFavoriteStore((state) => state.toggleFavorite);
  const toggleSection = useFavoriteStore((state) => state.toggleSection);
  const session = useSession();
  const isPlatformAdmin = session.data?.user.is_platform_admin === true;
  const favorites = favoriteNavItems(hrefs, isPlatformAdmin);

  function renderItems(items: NavItem[]) {
    return (
      <ul className="space-y-0.5">
        {items.map((item) => (
          <NavLink
            key={item.href}
            item={item}
            collapsed={collapsed}
            pathname={pathname}
            favorite={hrefs.includes(item.href)}
            onToggleFavorite={toggleFavorite}
          />
        ))}
      </ul>
    );
  }

  function renderSection(title: string, items: NavItem[]) {
    const isCollapsed = openSection !== title;
    const sectionId = `nav-section-${title.toLowerCase().replace(/[^a-z0-9]+/g, "-")}`;
    return (
      <div key={title} className="min-w-0">
        {collapsed ? (
          <div aria-hidden className="mx-2 mb-2 h-px bg-border" />
        ) : (
          <button
            type="button"
            className={cn(
              "flex h-9 w-full items-center gap-2 rounded-lg px-3 text-left text-[10px] font-semibold uppercase tracking-[0.12em] text-muted-foreground transition-colors hover:bg-muted/50",
            )}
            aria-expanded={!isCollapsed}
            aria-controls={sectionId}
            onClick={() => toggleSection(title)}
          >
            <span className="truncate">{title}</span>
            {isCollapsed ? <ChevronRight className="ml-auto size-3.5" aria-hidden /> : <ChevronDown className="ml-auto size-3.5" aria-hidden />}
          </button>
        )}
        {!isCollapsed || collapsed ? <div id={sectionId} className={cn(!collapsed && "mt-1")}>{renderItems(items)}</div> : null}
        {title === "Favorites" && items.length === 0 && !isCollapsed && !collapsed ? (
          <div className="mx-1 mt-1 rounded-lg px-3 py-2 text-xs text-muted-foreground">
            Pin tools with the star button.
          </div>
        ) : null}
      </div>
    );
  }

  return (
    <nav aria-label="Main" className={cn("flex-1 overflow-y-auto py-3", collapsed ? "space-y-3 px-3" : "space-y-3 px-3")}>
      {renderSection("Favorites", favorites)}
      {NAV_SECTIONS.map((section) => {
        const items = section.items.filter((item) => !item.adminOnly || isPlatformAdmin);
        return items.length ? renderSection(section.title, items) : null;
      })}
    </nav>
  );
}

function Disclaimer() {
  return (
    <p className="border-t px-4 py-3 text-[10px] leading-relaxed text-muted-foreground">
      TallyEntry is an independent product. It is not affiliated with or endorsed by Tally Solutions.
    </p>
  );
}

export function Sidebar() {
  const collapsed = useUiStore((s) => s.sidebarCollapsed);
  const mobileOpen = useUiStore((s) => s.mobileNavOpen);
  const setMobileOpen = useUiStore((s) => s.setMobileNavOpen);
  const pathname = usePathname();

  useEffect(() => {
    void useFavoriteStore.persist.rehydrate();
  }, []);

  // Close the mobile drawer after navigating.
  useEffect(() => {
    setMobileOpen(false);
  }, [pathname, setMobileOpen]);

  return (
    <>
      <aside
        className={cn(
          "no-print sticky top-0 hidden h-dvh shrink-0 flex-col border-r bg-surface transition-[width] duration-200 lg:flex",
          collapsed ? "w-[68px]" : "w-64",
        )}
      >
        <div className={cn("flex h-16 items-center border-b px-4", collapsed && "justify-center px-0")}>
          <Logo collapsed={collapsed} />
        </div>
        <NavList collapsed={collapsed} />
        {collapsed ? null : <Disclaimer />}
      </aside>

      {mobileOpen ? (
        <div className="no-print fixed inset-0 z-40 lg:hidden" role="dialog" aria-modal="true" aria-label="Navigation">
          <button
            type="button"
            aria-label="Close navigation"
            className="absolute inset-0 bg-foreground/40"
            onClick={() => setMobileOpen(false)}
          />
          <aside className="relative flex h-full w-72 max-w-[85vw] flex-col bg-surface shadow-pop">
            <div className="flex h-16 items-center justify-between border-b px-4">
              <Logo />
              <Button variant="ghost" size="icon" aria-label="Close navigation" onClick={() => setMobileOpen(false)}>
                <X />
              </Button>
            </div>
            <NavList collapsed={false} />
            <Disclaimer />
          </aside>
        </div>
      ) : null}
    </>
  );
}
