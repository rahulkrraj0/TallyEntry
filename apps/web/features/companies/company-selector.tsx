"use client";

import { Building2, ChevronsUpDown } from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect } from "react";

import { Button } from "@/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { Skeleton } from "@/components/ui/skeleton";
import { formatFinancialYear } from "@/lib/utils/format";
import { useWorkspaceStore } from "@/stores/workspace-store";

import { useCompanies } from "./api";

/** Resolve the active company from the store, falling back to the only company when there is just one. */
export function useActiveCompany() {
  const query = useCompanies();
  const activeId = useWorkspaceStore((s) => s.activeCompanyId);
  const setActiveId = useWorkspaceStore((s) => s.setActiveCompanyId);
  const companies = query.data;

  const active = companies?.find((c) => c.id === activeId) ?? null;

  useEffect(() => {
    if (!companies) return;
    // Drop a stale selection (company removed or belongs to another organization).
    if (activeId && !active) setActiveId(null);
    if (!activeId && companies.length === 1 && companies[0]) setActiveId(companies[0].id);
  }, [companies, activeId, active, setActiveId]);

  return { ...query, active };
}

export function CompanySelector() {
  const { data: companies, isPending, isError, active } = useActiveCompany();
  const setActiveId = useWorkspaceStore((s) => s.setActiveCompanyId);
  const router = useRouter();

  if (isPending) return <Skeleton className="h-9 w-48" />;

  if (isError) {
    return (
      <Button variant="outline" disabled title="Companies could not be loaded">
        <Building2 /> Companies unavailable
      </Button>
    );
  }

  if (companies.length === 0) {
    return (
      <Button asChild variant="outline">
        <Link href="/companies">
          <Building2 /> Discover companies
        </Link>
      </Button>
    );
  }

  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <Button variant="outline" className="max-w-64 justify-between" aria-label="Select company">
          <Building2 className="text-muted-foreground" />
          <span className="truncate">{active ? active.display_name || active.name : "Select company"}</span>
          <ChevronsUpDown className="text-muted-foreground" />
        </Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="start" className="w-72">
        <DropdownMenuLabel>Company</DropdownMenuLabel>
        {companies.map((company) => (
          <DropdownMenuItem
            key={company.id}
            selected={company.id === active?.id}
            onSelect={() => setActiveId(company.id)}
          >
            <span className="block truncate">{company.display_name || company.name}</span>
            <span className="block text-xs text-muted-foreground">
              {formatFinancialYear(company.financial_year_start, company.financial_year_end)}
              {company.tally_version ? ` · ${company.tally_version}` : ""}
            </span>
          </DropdownMenuItem>
        ))}
        <DropdownMenuSeparator />
        <DropdownMenuItem onSelect={() => router.push("/companies")}>Manage companies</DropdownMenuItem>
      </DropdownMenuContent>
    </DropdownMenu>
  );
}

/** Shows the active company's financial year. Read-only: the API exposes one FY per company. */
export function FinancialYearChip() {
  const { active } = useActiveCompany();
  if (!active) return null;
  return (
    <span
      className="hidden rounded-md border bg-surface px-2.5 py-1.5 text-xs font-medium text-muted-foreground md:inline-block"
      title="Financial year of the selected company (from Tally)"
    >
      {formatFinancialYear(active.financial_year_start, active.financial_year_end)}
    </span>
  );
}
