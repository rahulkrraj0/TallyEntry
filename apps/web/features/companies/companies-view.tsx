"use client";

import { Building2, Pencil, RefreshCw, Trash2 } from "lucide-react";
import Link from "next/link";
import { useState } from "react";

import { ConfirmDialog } from "@/components/dialogs/confirm-dialog";
import { EmptyState } from "@/components/feedback/empty-state";
import { ErrorState } from "@/components/feedback/error-state";
import { PageHeader } from "@/components/layout/page-header";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Dialog } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import { FormError } from "@/features/auth/form-error";
import { useSession } from "@/features/auth/api";
import { useConnectors } from "@/features/connectors/api";
import { formatFinancialYear, formatRelative } from "@/lib/utils/format";
import { useWorkspaceStore } from "@/stores/workspace-store";

import { useAssignCompanyConnector, useCompanies, useDeleteCompany, useDiscoverCompanies, useUpdateCompany } from "./api";

export function CompaniesView() {
  const companies = useCompanies();
  const connectors = useConnectors();
  const session = useSession();
  const discover = useDiscoverCompanies();
  const assignConnector = useAssignCompanyConnector();
  const remove = useDeleteCompany();
  const update = useUpdateCompany();
  const activeId = useWorkspaceStore((s) => s.activeCompanyId);
  const setActiveId = useWorkspaceStore((s) => s.setActiveCompanyId);
  const [chosen, setChosen] = useState<string>("");
  const [assignmentTargets, setAssignmentTargets] = useState<Record<string, string>>({});
  const [toRemove, setToRemove] = useState<{ id: string; name: string } | null>(null);
  const [renaming, setRenaming] = useState<{
    id: string;
    name: string;
    displayName: string;
    gstin: string;
    gstState: string;
    gstRegistrationType: string;
  } | null>(null);

  const editCompany = (company: NonNullable<typeof companies.data>[number]) => setRenaming({
    id: company.id,
    name: company.name,
    displayName: company.display_name ?? "",
    gstin: company.gstin ?? "",
    gstState: company.gst_state ?? "",
    gstRegistrationType: company.gst_registration_type ?? "Unregistered",
  });

  const usable = (connectors.data ?? []).filter((c) => !c.revoked);
  const connectorId = chosen || usable.find((c) => c.online)?.id || usable[0]?.id || "";
  const connectorName = (id: string) => connectors.data?.find((c) => c.id === id);
  const selected = connectors.data?.find((c) => c.id === connectorId);
  const canManageConnectors = session.data?.organization.role === "owner" || session.data?.organization.role === "admin";

  return (
    <>
      <PageHeader
        title="Companies"
        description="Companies found in Tally through your connector. Pick the one you want to work in."
        actions={
          <>
            {usable.length > 1 ? (
              <select
                aria-label="Connector to discover from"
                value={connectorId}
                onChange={(e) => setChosen(e.target.value)}
                className="h-9 rounded-md border border-input bg-surface px-3 text-sm"
              >
                {usable.map((c) => (
                  <option key={c.id} value={c.id}>
                    {c.name} {c.online ? "" : "(offline)"}
                  </option>
                ))}
              </select>
            ) : null}
            <Button
              onClick={() => connectorId && discover.mutate(connectorId)}
              disabled={!connectorId || discover.isPending || selected?.online === false}
              title={selected?.online === false ? "This connector is offline" : undefined}
            >
              <RefreshCw className={discover.isPending ? "animate-spin" : undefined} />
              {discover.isPending ? "Asking Tally…" : "Discover from Tally"}
            </Button>
          </>
        }
      />
      <div className="space-y-4">
        <FormError error={discover.error} />
        <FormError error={assignConnector.error} />
        {discover.isSuccess ? (
          <p role="status" className="text-sm text-muted-foreground">
            Tally returned {discover.data.length} {discover.data.length === 1 ? "company" : "companies"}.
          </p>
        ) : null}

        {companies.isPending ? (
          <div className="space-y-2">
            <Skeleton className="h-20" />
            <Skeleton className="h-20" />
          </div>
        ) : companies.isError ? (
          <ErrorState error={companies.error} onRetry={() => void companies.refetch()} />
        ) : companies.data.length === 0 ? (
          <EmptyState
            title="No companies yet"
            description={
              usable.length === 0
                ? "Register a connector first, then discover the companies open in Tally."
                : "Make sure Tally is open with a company loaded, then choose Discover from Tally."
            }
            action={
              usable.length === 0 ? (
                <Button asChild size="sm" variant="outline">
                  <Link href="/connectors">Register a connector</Link>
                </Button>
              ) : null
            }
          />
        ) : (
          <ul className="grid gap-3 lg:grid-cols-2">
            {companies.data.map((company) => {
              const connector = connectorName(company.connector_id);
              const active = company.id === activeId;
              return (
                <li key={company.id}>
                  <Card className={active ? "border-primary/60 ring-1 ring-primary/30" : undefined}>
                    <CardContent className="flex items-start justify-between gap-4 p-5">
                      <div className="flex min-w-0 gap-3">
                        <div className="flex size-9 shrink-0 items-center justify-center rounded-md bg-accent text-accent-foreground">
                          <Building2 className="size-4" aria-hidden />
                        </div>
                        <div className="min-w-0 space-y-1">
                          <p className="truncate text-sm font-semibold">{company.display_name || company.name}</p>
                          {company.display_name ? <p className="truncate text-xs text-muted-foreground">Tally name: {company.name}</p> : null}
                          <p className="text-xs text-muted-foreground">
                            {formatFinancialYear(company.financial_year_start, company.financial_year_end)}
                            {company.tally_version ? ` · ${company.tally_version}` : ""}
                          </p>
                          <p className="flex items-center gap-1.5 text-xs text-muted-foreground">
                            {connector ? (
                              <>
                                <span aria-hidden className={`size-1.5 rounded-full ${connector.online ? "bg-success" : "bg-destructive"}`} />
                                {connector.name} · {connector.online ? "online" : "offline"}
                              </>
                            ) : (
                              "Connector unknown"
                            )}
                          </p>
                          <p className="text-[11px] text-muted-foreground">Last discovered {formatRelative(company.last_discovered_at)}</p>
                          {canManageConnectors && usable.length > 0 ? (
                            <div className="flex flex-wrap items-center gap-2 pt-1">
                              <label className="sr-only" htmlFor={`company-connector-${company.id}`}>Connector for {company.name}</label>
                              <select
                                id={`company-connector-${company.id}`}
                                aria-label={`Connector for ${company.name}`}
                                className="h-8 max-w-48 rounded-md border border-input bg-background px-2 text-xs text-foreground"
                                value={assignmentTargets[company.id] ?? company.connector_id}
                                onChange={(event) => {
                                  const connectorId = event.target.value;
                                  setAssignmentTargets((current) => ({ ...current, [company.id]: connectorId }));
                                }}
                              >
                                {!usable.some((item) => item.id === company.connector_id) ? (
                                  <option value={company.connector_id} disabled>
                                    {connector?.name ?? "Unavailable connector"}
                                  </option>
                                ) : null}
                                {usable.map((item) => (
                                  <option key={item.id} value={item.id}>{item.name}</option>
                                ))}
                              </select>
                              <Button
                                size="sm"
                                variant="outline"
                                disabled={assignConnector.isPending || (assignmentTargets[company.id] ?? company.connector_id) === company.connector_id}
                                onClick={() => assignConnector.mutate(
                                  { companyId: company.id, connectorId: assignmentTargets[company.id] ?? company.connector_id },
                                  { onSuccess: () => setAssignmentTargets((current) => { const next = { ...current }; delete next[company.id]; return next; }) },
                                )}
                              >
                                Assign
                              </Button>
                            </div>
                          ) : null}
                        </div>
                      </div>
                      {active ? (
                        <div className="flex items-center gap-2">
                          <div className="flex items-center gap-1">
                            <Badge variant="primary">Active</Badge>
                            <Button variant="ghost" size="icon" aria-label={`Edit ${company.name}`} onClick={() => editCompany(company)}>
                              <Pencil />
                            </Button>
                          </div>
                          <Button variant="ghost" size="icon" aria-label={`Unlink ${company.name}`} onClick={() => setToRemove({ id: company.id, name: company.name })}>
                            <Trash2 />
                          </Button>
                        </div>
                      ) : (
                        <div className="flex items-center gap-2">
                          <Button size="sm" variant="outline" onClick={() => setActiveId(company.id)}>Use this company</Button>
                          <Button variant="ghost" size="icon" aria-label={`Edit ${company.name}`} onClick={() => editCompany(company)}>
                            <Pencil />
                          </Button>
                          <Button variant="ghost" size="icon" aria-label={`Unlink ${company.name}`} onClick={() => setToRemove({ id: company.id, name: company.name })}>
                            <Trash2 />
                          </Button>
                        </div>
                      )}
                    </CardContent>
                  </Card>
                </li>
              );
            })}
          </ul>
        )}
      </div>
      <ConfirmDialog
        open={toRemove !== null}
        title={`Unlink ${toRemove?.name ?? "company"}?`}
        description="This removes the company from this TallyEntry workspace only. It does not delete or change anything in Tally. You can discover it again later."
        confirmLabel="Unlink company"
        destructive
        pending={remove.isPending}
        error={remove.error}
        onClose={() => { setToRemove(null); remove.reset(); }}
        onConfirm={() => {
          if (!toRemove) return;
          remove.mutate(toRemove.id, {
            onSuccess: () => {
              if (activeId === toRemove.id) setActiveId(null);
              setToRemove(null);
            },
          });
        }}
      />
      <Dialog
        open={renaming !== null}
        title={`Company details: ${renaming?.name ?? ""}`}
        description="The display label and GST registration details are stored in TallyEntry. They do not change the Tally company setup."
        onClose={() => { setRenaming(null); update.reset(); }}
      >
        {renaming ? (
          <form className="space-y-3" onSubmit={(event) => {
            event.preventDefault();
            update.mutate({
              id: renaming.id,
              display_name: renaming.displayName.trim() || null,
              gstin: renaming.gstin.trim().toUpperCase() || null,
              gst_state: renaming.gstState || null,
              gst_registration_type: renaming.gstRegistrationType || null,
            }, { onSuccess: () => setRenaming(null) });
          }}>
            <label className="grid gap-1 text-xs text-muted-foreground">
              Display label
              <Input value={renaming.displayName} maxLength={255} onChange={(event) => setRenaming({ ...renaming, displayName: event.target.value })} placeholder={renaming.name} />
            </label>
            <label className="grid gap-1 text-xs text-muted-foreground">
              GST registration type
              <select
                className="h-9 rounded-md border border-input bg-background px-3 text-sm text-foreground"
                value={renaming.gstRegistrationType}
                onChange={(event) => setRenaming({ ...renaming, gstRegistrationType: event.target.value })}
              >
                {["Unregistered", "Regular", "Composition", "SEZ", "Deemed Export"].map((type) => <option key={type}>{type}</option>)}
              </select>
            </label>
            <label className="grid gap-1 text-xs text-muted-foreground">
              GSTIN
              <Input value={renaming.gstin} maxLength={15} onChange={(event) => setRenaming({ ...renaming, gstin: event.target.value.toUpperCase() })} placeholder="15-character GSTIN" />
            </label>
            <label className="grid gap-1 text-xs text-muted-foreground">
              Registered state
              <select
                className="h-9 rounded-md border border-input bg-background px-3 text-sm text-foreground"
                value={renaming.gstState}
                onChange={(event) => setRenaming({ ...renaming, gstState: event.target.value })}
              >
                <option value="">Select state</option>
                {[
                  "Jammu and Kashmir", "Himachal Pradesh", "Punjab", "Chandigarh", "Uttarakhand", "Haryana", "Delhi",
                  "Rajasthan", "Uttar Pradesh", "Bihar", "Sikkim", "Arunachal Pradesh", "Nagaland", "Manipur", "Mizoram",
                  "Tripura", "Meghalaya", "Assam", "West Bengal", "Jharkhand", "Odisha", "Chhattisgarh", "Madhya Pradesh",
                  "Gujarat", "Dadra and Nagar Haveli and Daman and Diu", "Maharashtra", "Andhra Pradesh", "Karnataka",
                  "Goa", "Lakshadweep", "Kerala", "Tamil Nadu", "Puducherry", "Andaman and Nicobar Islands", "Telangana",
                  "Ladakh", "Other Territory",
                ].map((state) => <option key={state}>{state}</option>)}
              </select>
            </label>
            {update.isError ? <FormError error={update.error} /> : null}
            <div className="flex justify-end gap-2">
              <Button type="button" variant="outline" onClick={() => setRenaming(null)} disabled={update.isPending}>Cancel</Button>
              <Button type="submit" disabled={update.isPending}>{update.isPending ? "Saving…" : "Save label"}</Button>
            </div>
          </form>
        ) : null}
      </Dialog>
    </>
  );
}
