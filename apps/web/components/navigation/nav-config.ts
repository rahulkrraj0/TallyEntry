/**
 * Single source of truth for sidebar navigation AND for what the backend supports.
 * Pure data (no React) so it can be unit-tested. Keep in sync with docs/BACKEND_CONTRACT.md.
 *
 * availability:
 *  - supported:   the backend exposes everything this page needs (UI lands in `phase`)
 *  - partial:     some of the page can use real data; the rest is marked unavailable
 *  - unsupported: no backend contract yet; the page explains what is missing
 */
export type Availability = "supported" | "partial" | "unsupported";

export type IconName =
  | "LayoutDashboard"
  | "Building2"
  | "PlugZap"
  | "FolderTree"
  | "BookOpen"
  | "Boxes"
  | "Package"
  | "Ruler"
  | "Warehouse"
  | "Target"
  | "Layers"
  | "FileType"
  | "TrendingUp"
  | "ShoppingCart"
  | "ArrowUpRight"
  | "ArrowDownLeft"
  | "ArrowLeftRight"
  | "NotebookPen"
  | "FileMinus"
  | "FilePlus"
  | "Files"
  | "BarChart3"
  | "Move"
  | "Calendar"
  | "Scale"
  | "LineChart"
  | "PieChart"
  | "Wallet"
  | "Landmark"
  | "HandCoins"
  | "Receipt"
  | "ScanLine"
  | "FileUp"
  | "FileCode"
  | "Sheet"
  | "History"
  | "RefreshCw"
  | "Activity"
  | "Users"
  | "CircleHelp"
  | "CreditCard"
  | "ShieldCheck"
  | "Sparkles"
  | "Settings";

export interface NavItem {
  label: string;
  href: string;
  icon: IconName;
  availability: Availability;
  adminOnly?: boolean;
  /** Phase in which the UI for a supported/partial item is built. */
  phase?: number;
  /** For unsupported/partial items: what the backend is missing. */
  missing?: string;
}

export interface NavSection {
  title: string;
  items: NavItem[];
}

export const NAV_SECTIONS: NavSection[] = [
  {
    title: "Workspace",
    items: [
      {
        label: "Dashboard",
        href: "/dashboard",
        icon: "LayoutDashboard",
        availability: "supported",
      },
      { label: "Companies", href: "/companies", icon: "Building2", availability: "supported", phase: 2 },
      {
        label: "Tally Connector",
        href: "/connectors",
        icon: "PlugZap",
        availability: "partial",
        phase: 2,
        missing: "Test connection, logs, history and Tally version are not exposed by the API.",
      },
    ],
  },
  {
    title: "Document Center",
    items: [
      { label: "All Documents", href: "/documents", icon: "Files", availability: "supported", phase: 6 },
      { label: "Bank Statements", href: "/documents/bank-statements", icon: "Landmark", availability: "supported", phase: 5 },

      { label: "Invoice PDFs", href: "/documents/scanner", icon: "ScanLine", availability: "partial", phase: 6, missing: "Selectable-text invoice PDFs can be previewed; scanned files and images can be stored, but OCR is not available." },


      { label: "Excel Import", href: "/documents/excel-import", icon: "Sheet", availability: "supported", phase: 6 },
      { label: "CSV Import", href: "/documents/csv-import", icon: "Sheet", availability: "supported", phase: 6 },
      { label: "Export History", href: "/documents/exports", icon: "History", availability: "supported", phase: 6 },
    ],
  },
  {
    title: "Accounting Masters",
    items: [
      { label: "Ledgers", href: "/masters/ledgers", icon: "BookOpen", availability: "supported", phase: 3 },
      { label: "Stock Groups", href: "/masters/stock-groups", icon: "Boxes", availability: "supported", phase: 4 },
      { label: "Stock Items", href: "/masters/stock-items", icon: "Package", availability: "supported", phase: 4 },
      { label: "Units", href: "/masters/units", icon: "Ruler", availability: "supported", phase: 4 },
      { label: "Godowns", href: "/masters/godowns", icon: "Warehouse", availability: "supported", phase: 4 },
      { label: "Cost Centres", href: "/masters/cost-centres", icon: "Target", availability: "supported", phase: 4 },
      { label: "Cost Categories", href: "/masters/cost-categories", icon: "Layers", availability: "supported", phase: 4 },
    ],
  },
  {
    title: "Transactions",
    items: [
      { label: "Sales", href: "/sales", icon: "TrendingUp", availability: "supported", phase: 4 },
      { label: "Purchase", href: "/purchase", icon: "ShoppingCart", availability: "supported", phase: 4 },
      { label: "Payment", href: "/banking/payment", icon: "ArrowUpRight", availability: "supported", phase: 4 },
      { label: "Receipt", href: "/banking/receipt", icon: "ArrowDownLeft", availability: "supported", phase: 4 },
      { label: "Contra", href: "/banking/contra", icon: "ArrowLeftRight", availability: "supported", phase: 4 },
      { label: "Journal", href: "/vouchers/journal", icon: "NotebookPen", availability: "supported", phase: 4 },
      { label: "Credit Notes", href: "/vouchers/credit-notes", icon: "FileMinus", availability: "supported", phase: 4 },
      { label: "Debit Notes", href: "/vouchers/debit-notes", icon: "FilePlus", availability: "supported", phase: 4 },
      { label: "All Vouchers", href: "/vouchers", icon: "Files", availability: "supported", phase: 4 },
    ],
  },
  
  {
    title: "Reports",
    items: [
      { label: "Daybook", href: "/reports/daybook", icon: "Calendar", availability: "supported", phase: 4 },
      { label: "Ledger Report", href: "/reports/ledger", icon: "BookOpen", availability: "supported", phase: 4 },
      { label: "Trial Balance", href: "/reports/trial-balance", icon: "Scale", availability: "supported", phase: 4 },
      { label: "Profit & Loss", href: "/reports/profit-loss", icon: "LineChart", availability: "supported", phase: 4 },
      { label: "Balance Sheet", href: "/reports/balance-sheet", icon: "PieChart", availability: "supported", phase: 4 },
      { label: "Cash Book", href: "/reports/cash-book", icon: "Wallet", availability: "supported", phase: 4 },
      { label: "Bank Book", href: "/reports/bank-book", icon: "Landmark", availability: "supported", phase: 4 },
      { label: "Receivables", href: "/reports/receivables", icon: "HandCoins", availability: "supported", phase: 4 },
      { label: "Payables", href: "/reports/payables", icon: "Receipt", availability: "supported", phase: 4 },
      { label: "Sales Register", href: "/reports/sales-register", icon: "TrendingUp", availability: "supported", phase: 4 },
      { label: "Purchase Register", href: "/reports/purchase-register", icon: "ShoppingCart", availability: "supported", phase: 4 },
      { label: "Stock Reports", href: "/reports/stock", icon: "Package", availability: "supported", phase: 4 },
    ],
  },
  
  {
    title: "Inventory",
    items: [
      { label: "Stock Summary", href: "/inventory/stock-summary", icon: "BarChart3", availability: "supported", phase: 4 },
      { label: "Stock Movements", href: "/inventory/stock-movements", icon: "Move", availability: "supported", phase: 4 },
      { label: "Godown Management", href: "/inventory/godowns", icon: "Warehouse", availability: "supported", phase: 4 },
      { label: "Stock Valuation", href: "/inventory/valuation", icon: "Scale", availability: "supported", phase: 4 },
    ],
  },
  {
    title: "Administration",
    items: [
      { label: "Admin overview", href: "/platform-admin", icon: "ShieldCheck", availability: "supported", adminOnly: true },
      { label: "Organizations & users", href: "/platform-admin/organizations", icon: "Users", availability: "supported", adminOnly: true },
      { label: "Payment review", href: "/platform-admin/payments", icon: "CreditCard", availability: "supported", adminOnly: true },
      { label: "Format reviews", href: "/platform-admin/import-reviews", icon: "FileType", availability: "supported", adminOnly: true },
      { label: "Unsupported files", href: "/platform-admin/unsupported-files", icon: "Files", availability: "supported", adminOnly: true },
      { label: "AI & Credits", href: "/platform-admin/ai", icon: "Sparkles", availability: "supported", adminOnly: true },
      { label: "Referrals & payouts", href: "/platform-admin/referrals", icon: "HandCoins", availability: "supported", adminOnly: true },
      { label: "Admin audit log", href: "/platform-admin/audit", icon: "History", availability: "supported", adminOnly: true },
      { label: "Database backup", href: "/platform-admin/database", icon: "Files", availability: "supported", adminOnly: true },
    ],
  },
  {
    title: "System",
    items: [
      {
        label: "Synchronization",
        href: "/sync",
        icon: "RefreshCw",
        availability: "partial",
        phase: 8,
        missing: "Sync now, retry, reconcile, conflicts and logs have no endpoints. Job counts by status are available.",
      },
      { label: "Jobs & Activity", href: "/sync/jobs", icon: "Activity", availability: "supported", phase: 8 },
      { label: "Users & Permissions", href: "/users", icon: "Users", availability: "supported", phase: 9 },
      { label: "Billing & Subscription", href: "/subscription", icon: "CreditCard", availability: "supported", phase: 10 },
      { label: "AI & Credits", href: "/settings/ai", icon: "Sparkles", availability: "supported" },
      { label: "Help & Support", href: "/support", icon: "CircleHelp", availability: "supported", phase: 10 },
      {
        label: "Audit Logs",
        href: "/users/audit-logs",
        icon: "ShieldCheck",
        availability: "supported",
        phase: 7,
      },
      {
        label: "Settings",
        href: "/settings",
        icon: "Settings",
        availability: "partial",
        phase: 9,
        missing: "Organization settings (none exist in the API yet). Account security is available.",
      },
    ],
  },
];

export const ALL_NAV_ITEMS: NavItem[] = NAV_SECTIONS.flatMap((section) => section.items);

export function favoriteNavItems(hrefs: string[], isPlatformAdmin = false): NavItem[] {
  const favoriteHrefs = new Set(hrefs);
  return ALL_NAV_ITEMS.filter((item) => favoriteHrefs.has(item.href) && (!item.adminOnly || isPlatformAdmin));
}

/** Resolve the nav entry for a pathname: exact match first, then the longest matching prefix. */
export function findNavItem(pathname: string): NavItem | undefined {
  const path = pathname.length > 1 ? pathname.replace(/\/+$/, "") : pathname;
  const exact = ALL_NAV_ITEMS.find((item) => item.href === path);
  if (exact) return exact;

  let best: NavItem | undefined;
  for (const item of ALL_NAV_ITEMS) {
    if (path.startsWith(`${item.href}/`) && (!best || item.href.length > best.href.length)) {
      best = item;
    }
  }
  return best;
}

export function isActivePath(pathname: string, href: string): boolean {
  const item = findNavItem(pathname);
  return item?.href === href;
}
