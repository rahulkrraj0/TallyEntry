"use client";

import { ChevronDown } from "lucide-react";
import Link from "next/link";
import { useMemo, useState } from "react";

import { ErrorState } from "@/components/feedback/error-state";
import { PageHeader } from "@/components/layout/page-header";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Dialog } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { DEFAULT_PAGE_SIZE, Pagination, paginateRows } from "@/components/ui/pagination";
import { Skeleton } from "@/components/ui/skeleton";
import { useSession } from "@/features/auth/api";
import { AdminAiView } from "@/features/ai-assistant/admin-ai-view";
import { FormError } from "@/features/auth/form-error";
import {
  useAdminAudit,
  useAdminDatabaseBackup,
  useAdminDatabaseRestore,
  useAdminImportTemplateReviews,
  useAdminOverview,
  useAdminUnsupportedFiles,
  useDeleteUnsupportedFile,
  useDownloadUnsupportedFile,
  useGrantSubscription,
  useMarkRewardPaid,
  useReviewPayment,
  useReviewImportTemplate,
  useSetUserActive,
  useUpdateUnsupportedFileStatus,
} from "./api";

export type PlatformAdminSection =
  | "overview"
  | "organizations"
  | "payments"
  | "import-reviews"
  | "unsupported-files"
  | "ai"
  | "referrals"
  | "audit"
  | "database";

const ADMIN_SECTIONS: Array<{ key: Exclude<PlatformAdminSection, "overview">; title: string; description: string; href: string }> = [
  { key: "organizations", title: "Organizations & users", description: "Review trials, organizations, user access, and subscriptions.", href: "/platform-admin/organizations" },
  { key: "payments", title: "Payment review", description: "Manually review submitted payment references.", href: "/platform-admin/payments" },
  { key: "import-reviews", title: "Format reviews", description: "Review custom import formats submitted for administrator review.", href: "/platform-admin/import-reviews" },
  { key: "unsupported-files", title: "Unsupported files", description: "Download user-uploaded invoices, documents, and bank statements that failed parsing.", href: "/platform-admin/unsupported-files" },
  { key: "ai", title: "AI & Credits", description: "Manage OpenRouter fallback keys, free starter credits, markup, UPI recharges & net profit.", href: "/platform-admin/ai" },
  { key: "referrals", title: "Referrals & payouts", description: "Review referral rewards and payout details.", href: "/platform-admin/referrals" },
  { key: "audit", title: "Admin audit log", description: "Inspect recorded platform administrator actions.", href: "/platform-admin/audit" },
  { key: "database", title: "Database backup", description: "Export or restore PostgreSQL data without document records or files.", href: "/platform-admin/database" },
];

function date(value: string | null): string {
  return value ? new Intl.DateTimeFormat(undefined, { dateStyle: "medium" }).format(new Date(value)) : "—";
}

function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
}

export function PlatformAdminView({ section = "overview" }: { section?: PlatformAdminSection }) {
  const session = useSession();
  const isAdmin = session.data?.user.is_platform_admin === true;
  const needsOverview = section === "organizations" || section === "payments" || section === "referrals";
  const overview = useAdminOverview(isAdmin && needsOverview);
  const [auditPage, setAuditPage] = useState(0);
  const [payoutsPage, setPayoutsPage] = useState(1);
  const [rewardsPage, setRewardsPage] = useState(1);
  const audit = useAdminAudit(isAdmin && section === "audit", auditPage);
  const templateReviews = useAdminImportTemplateReviews(isAdmin && section === "import-reviews");
  const [unsupportedStatus, setUnsupportedStatus] = useState<"open" | "resolved" | "all">("open");
  const unsupportedFiles = useAdminUnsupportedFiles(isAdmin && section === "unsupported-files", unsupportedStatus);
  const downloadUnsupportedFile = useDownloadUnsupportedFile();
  const updateUnsupportedFileStatus = useUpdateUnsupportedFileStatus();
  const deleteUnsupportedFile = useDeleteUnsupportedFile();
  const databaseBackup = useAdminDatabaseBackup();
  const databaseRestore = useAdminDatabaseRestore();
  const review = useReviewPayment();
  const reviewImportTemplate = useReviewImportTemplate();
  const markRewardPaid = useMarkRewardPaid();
  const grantSubscription = useGrantSubscription();
  const setUserActive = useSetUserActive();
  const [search, setSearch] = useState("");
  const [restoreFile, setRestoreFile] = useState<File | null>(null);
  const [restoreDatabaseName, setRestoreDatabaseName] = useState(
    () => `tallyentry_restore_${new Date().toISOString().replace(/\D/g, "").slice(0, 14)}`,
  );
  const [restoreFileInputKey, setRestoreFileInputKey] = useState(0);
  const [decision, setDecision] = useState<{ id: string; organization: string; action: "approve" | "reject" } | null>(null);
  const [reason, setReason] = useState("");
  const [grant, setGrant] = useState<{ id: string; name: string } | null>(null);
  const [userAction, setUserAction] = useState<{ id: string; name: string; activate: boolean } | null>(null);
  const [templateDecision, setTemplateDecision] = useState<{
    id: string;
    name: string;
    status: "approved" | "rejected";
  } | null>(null);

  const query = search.trim().toLocaleLowerCase();
  const allUsers = overview.data?.users ?? [];
  const organizationTrees = useMemo(() => (overview.data?.organizations ?? []).map((org) => {
    const members = new Map<string, { user: (typeof allUsers)[number]; role: string }>();
    for (const user of allUsers) {
      const membership = user.organizations.find((item) => item.id === org.organization_id);
      const matchesOwner = org.owner_email?.toLocaleLowerCase() === user.email.toLocaleLowerCase();
      if (membership || matchesOwner) {
        members.set(user.user_id, { user, role: matchesOwner ? "owner" : membership?.role ?? "owner" });
      }
    }
    return { org, members: [...members.values()] };
  }).filter(({ org, members }) => {
    if (!query) return true;
    const organizationText = `${org.organization_name} ${org.owner_name ?? ""} ${org.owner_email ?? ""} ${org.owner_contact_phone ?? ""}`;
    const memberText = members.map(({ user }) => `${user.full_name} ${user.email} ${user.contact_phone ?? ""}`).join(" ");
    return `${organizationText} ${memberText}`.toLocaleLowerCase().includes(query);
  }), [overview.data?.organizations, allUsers, query]);
  const unassignedUsers = allUsers.filter((user) =>
    user.organizations.length === 0 &&
    !(overview.data?.organizations ?? []).some((org) => org.owner_email?.toLocaleLowerCase() === user.email.toLocaleLowerCase()) &&
    `${user.full_name} ${user.email} ${user.contact_phone ?? ""}`.toLocaleLowerCase().includes(query),
  );

  if (session.isPending) return <Skeleton className="h-64" />;
  if (session.isError) return <ErrorState error={session.error} />;
  if (!isAdmin) {
    return (
      <>
        <PageHeader title="Platform administration" />
        <div className="space-y-3">
          <p role="alert" className="text-sm text-destructive">
            Access denied. Platform administration requires an account configured in the admin allowlist and a verified email address.
          </p>
          <p className="text-sm text-muted-foreground">
            Email verified: {session.data.user.email_verified ? "Yes" : "No"}
          </p>
        </div>
      </>
    );
  }
  if (needsOverview && overview.isPending) return <Skeleton className="h-64" />;
  if (needsOverview && overview.isError) return <ErrorState error={overview.error} onRetry={() => void overview.refetch()} />;

  const pendingPayments = (overview.data?.payments ?? []).filter((payment) => payment.status === "pending");
  const rewards = overview.data?.referral_rewards ?? [];
  const payoutsDue = overview.data?.payouts_due ?? [];
  const pageTitle = section === "overview"
    ? "Platform administration"
    : ADMIN_SECTIONS.find((item) => item.key === section)?.title ?? "Platform administration";

  return (
    <>
      <PageHeader
        title={pageTitle}
        description={section === "overview"
          ? "Choose an administration area. These tools are only available to verified platform administrators."
          : "Platform administrator tools. Access is verified by the server for every administrative request."}
      />
      <div className="space-y-5">
        {section === "overview" ? (
          <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-3">
            {ADMIN_SECTIONS.map((item) => (
              <Link key={item.key} href={item.href} className="rounded-lg border bg-card p-4 shadow-card transition-colors hover:bg-muted/40">
                <h2 className="font-semibold">{item.title}</h2>
                <p className="mt-1 text-sm text-muted-foreground">{item.description}</p>
              </Link>
            ))}
          </div>
        ) : null}
        {section === "organizations" ? (
          <Input aria-label="Search users and organizations" placeholder="Search organization, owner, or user" value={search} onChange={(event) => setSearch(event.target.value)} />
        ) : null}
        {section === "database" ? (
        <Card>
          <CardHeader>
            <CardTitle>Database backup and restore</CardTitle>
            <CardDescription>
              Restricted to verified platform administrators. Backups exclude document records and uploaded files.
              Restores create a separate database and never switch or overwrite the active database.
            </CardDescription>
          </CardHeader>
          <CardContent className="space-y-4">
            {databaseBackup.isError ? <FormError error={databaseBackup.error} /> : null}
            {databaseRestore.isError ? <FormError error={databaseRestore.error} /> : null}
            {databaseRestore.isSuccess ? (
              <p role="status" className="rounded-md border border-success/30 bg-success/10 p-3 text-sm">
                Restored to <code>{databaseRestore.data.database_name}</code>. {databaseRestore.data.message}
                Set <code>POSTGRES_DB</code> on the server to this database name and restart the API and web services when you are ready to switch.
              </p>
            ) : null}
            <div className="space-y-2">
              <h3 className="text-sm font-medium">Export backup</h3>
              <p className="text-xs text-muted-foreground">
                Downloads a PostgreSQL archive to your computer. The server does not keep a backup copy.
              </p>
              <Button
                variant="outline"
                disabled={databaseBackup.isPending || databaseRestore.isPending}
                onClick={() => databaseBackup.mutate()}
              >
                {databaseBackup.isPending ? "Creating backup…" : "Create and download backup"}
              </Button>
            </div>
            <div className="space-y-3 border-t pt-4">
              <div>
                <h3 className="text-sm font-medium">Import backup into a new database</h3>
                <p className="text-xs text-muted-foreground">
                  Select a backup archive created by TallyEntry. Archives containing document records are rejected.
                  Archives are limited to 512 MB, and the configured database role must have permission to create databases.
                </p>
              </div>
              <label className="grid max-w-xl gap-1 text-sm">
                Backup archive (.dump)
                <Input
                  key={restoreFileInputKey}
                  type="file"
                  accept=".dump,application/octet-stream"
                  onChange={(event) => {
                    setRestoreFile(event.target.files?.[0] ?? null);
                    databaseRestore.reset();
                  }}
                  disabled={databaseRestore.isPending || databaseBackup.isPending}
                />
              </label>
              <label className="grid max-w-xl gap-1 text-sm">
                New database name
                <Input
                  value={restoreDatabaseName}
                  onChange={(event) => {
                    setRestoreDatabaseName(event.target.value);
                    databaseRestore.reset();
                  }}
                  pattern="tallyentry_restore_[a-z0-9_]+"
                  maxLength={63}
                  autoComplete="off"
                  disabled={databaseRestore.isPending || databaseBackup.isPending}
                />
                <span className="text-xs text-muted-foreground">
                  Must start with <code>tallyentry_restore_</code>. This operation will not change the active database.
                </span>
              </label>
              <Button
                variant="destructive"
                disabled={
                  !restoreFile ||
                  !/^tallyentry_restore_[a-z0-9_]{1,44}$/.test(restoreDatabaseName) ||
                  databaseRestore.isPending ||
                  databaseBackup.isPending
                }
                onClick={() => {
                  if (restoreFile) {
                    databaseRestore.mutate(
                      { file: restoreFile, databaseName: restoreDatabaseName },
                      {
                        onSuccess: () => {
                          setRestoreFile(null);
                          setRestoreFileInputKey((key) => key + 1);
                        },
                      },
                    );
                  }
                }}
              >
                {databaseRestore.isPending ? "Restoring…" : "Restore into new database"}
              </Button>
            </div>
          </CardContent>
        </Card>
        ) : null}
        {section === "import-reviews" ? (
        <Card>
          <CardHeader>
            <CardTitle>Custom formats awaiting review ({templateReviews.data?.length ?? 0})</CardTitle>
            <CardDescription>
              Formats enter this queue after 11 distinct imports have successfully posted to Tally. Approval records an admin review; it does not automatically change supported parsers.
            </CardDescription>
          </CardHeader>
          <CardContent>
            {templateReviews.isError ? <FormError error={templateReviews.error} /> : null}
            {reviewImportTemplate.isError ? <FormError error={reviewImportTemplate.error} /> : null}
            {templateReviews.isPending ? (
              <Skeleton className="h-16" />
            ) : templateReviews.data?.length ? (
              <ul className="divide-y">
                {templateReviews.data.map((template) => (
                  <li key={template.id} className="space-y-3 py-4 first:pt-0 last:pb-0">
                    <div className="flex flex-wrap items-start justify-between gap-3">
                      <div className="text-sm">
                        <p className="font-medium">{template.name} · {template.kind.replace("_", " ")} · {template.file_format}</p>
                        <p className="text-xs text-muted-foreground">
                          {template.organization_name} / {template.company_name} · {template.successful_uses} successful imports · created {date(template.created_at)}
                        </p>
                      </div>
                      <div className="flex gap-2">
                        <Button
                          size="sm"
                          disabled={reviewImportTemplate.isPending}
                          onClick={() => { setReason(""); setTemplateDecision({ id: template.id, name: template.name, status: "approved" }); }}
                        >
                          Approve review
                        </Button>
                        <Button
                          size="sm"
                          variant="destructive"
                          disabled={reviewImportTemplate.isPending}
                          onClick={() => { setReason(""); setTemplateDecision({ id: template.id, name: template.name, status: "rejected" }); }}
                        >
                          Reject
                        </Button>
                      </div>
                    </div>
                    <div className="flex flex-wrap gap-2">
                      {Object.entries(template.mapping).map(([field, source]) => (
                        <Badge key={field} variant="neutral">{field} ← {source}</Badge>
                      ))}
                    </div>
                  </li>
                ))}
              </ul>
            ) : <p className="text-sm text-muted-foreground">No custom formats are awaiting review.</p>}
          </CardContent>
        </Card>
        ) : null}
        {section === "ai" ? <AdminAiView isAdmin={isAdmin} /> : null}
        {section === "unsupported-files" ? (
        <Card>
          <CardHeader className="flex flex-wrap items-start justify-between gap-3 sm:flex-row">
            <div>
              <CardTitle>Unsupported uploaded files ({unsupportedFiles.data?.length ?? 0})</CardTitle>
              <CardDescription>
                Original files saved when an uploaded invoice, document, or bank statement could not be parsed. Download them to add parser support.
              </CardDescription>
            </div>
            <div className="flex gap-2">
              {(["open", "resolved", "all"] as const).map((statusOption) => (
                <Button
                  key={statusOption}
                  size="sm"
                  variant={unsupportedStatus === statusOption ? "default" : "outline"}
                  onClick={() => setUnsupportedStatus(statusOption)}
                >
                  {statusOption === "open" ? "Open" : statusOption === "resolved" ? "Resolved" : "All"}
                </Button>
              ))}
            </div>
          </CardHeader>
          <CardContent>
            {unsupportedFiles.isError ? <FormError error={unsupportedFiles.error} /> : null}
            {downloadUnsupportedFile.isError ? <FormError error={downloadUnsupportedFile.error} /> : null}
            {updateUnsupportedFileStatus.isError ? <FormError error={updateUnsupportedFileStatus.error} /> : null}
            {deleteUnsupportedFile.isError ? <FormError error={deleteUnsupportedFile.error} /> : null}
            {unsupportedFiles.isPending ? (
              <Skeleton className="h-24" />
            ) : unsupportedFiles.data?.length ? (
              <ul className="divide-y">
                {unsupportedFiles.data.map((item) => {
                  const busy = updateUnsupportedFileStatus.isPending || deleteUnsupportedFile.isPending;
                  return (
                    <li key={item.id} className="space-y-2 py-4 first:pt-0 last:pb-0">
                      <div className="flex flex-wrap items-start justify-between gap-3">
                        <div className="min-w-0 flex-1 space-y-1 text-sm">
                          <div className="flex flex-wrap items-center gap-2">
                            <span className="break-all font-medium">{item.filename}</span>
                            <Badge variant="neutral">{item.source.replace("_", " ")}</Badge>
                            <Badge variant={item.status === "resolved" ? "success" : "warning"}>
                              {item.status}
                            </Badge>
                            <Badge variant="neutral">{item.occurrences} {item.occurrences === 1 ? "attempt" : "attempts"}</Badge>
                          </div>
                          <p className="text-xs text-muted-foreground">
                            {item.organization_name ?? item.organization_id}
                            {item.company_name ? ` / ${item.company_name}` : ""}
                            {" · "}reported by {item.reported_by}
                            {" · "}{formatBytes(item.size_bytes)}
                            {" · "}last seen {date(item.last_seen_at)}
                            {item.resolved_by ? ` · resolved by ${item.resolved_by}` : ""}
                          </p>
                          <p className="text-xs text-destructive">{item.error_message}</p>
                        </div>
                        <div className="flex flex-wrap gap-2">
                          <Button
                            size="sm"
                            variant="outline"
                            disabled={downloadUnsupportedFile.isPending}
                            onClick={() => downloadUnsupportedFile.mutate({ id: item.id, filename: item.filename })}
                          >
                            Download
                          </Button>
                          <Button
                            size="sm"
                            variant="outline"
                            disabled={busy}
                            onClick={() =>
                              updateUnsupportedFileStatus.mutate({
                                id: item.id,
                                status: item.status === "resolved" ? "open" : "resolved",
                              })
                            }
                          >
                            {item.status === "resolved" ? "Reopen" : "Mark resolved"}
                          </Button>
                          <Button
                            size="sm"
                            variant="destructive"
                            disabled={busy}
                            onClick={() => deleteUnsupportedFile.mutate(item.id)}
                          >
                            Delete
                          </Button>
                        </div>
                      </div>
                    </li>
                  );
                })}
              </ul>
            ) : (
              <p className="text-sm text-muted-foreground">
                No {unsupportedStatus === "all" ? "" : `${unsupportedStatus} `}unsupported files recorded.
              </p>
            )}
          </CardContent>
        </Card>
        ) : null}
        {section === "payments" ? (
        <Card>
          <CardHeader>
            <CardTitle>Pending payment references ({pendingPayments.length})</CardTitle>
            <CardDescription>Approve only after checking your actual payment record. Demo QR/reference submissions are not proof of payment.</CardDescription>
          </CardHeader>
          <CardContent>
            {pendingPayments.length ? (
              <ul className="divide-y">
                {pendingPayments.map((payment) => (
                  <li key={payment.id} className="flex flex-wrap items-center justify-between gap-3 py-3 first:pt-0 last:pb-0">
                    <div className="text-sm">
                      <p className="font-medium">{payment.organization_name} · ₹{(payment.amount_paise / 100).toFixed(2)}</p>
                      <p className="text-xs text-muted-foreground">Reference {payment.payment_reference} · submitted {date(payment.submitted_at)}</p>
                    </div>
                    <div className="flex gap-2">
                      <Button size="sm" disabled={review.isPending} onClick={() => { setReason(""); setDecision({ id: payment.id, organization: payment.organization_name, action: "approve" }); }}>Approve 28 days</Button>
                      <Button size="sm" variant="destructive" disabled={review.isPending} onClick={() => { setReason(""); setDecision({ id: payment.id, organization: payment.organization_name, action: "reject" }); }}>Reject</Button>
                    </div>
                  </li>
                ))}
              </ul>
            ) : <p className="text-sm text-muted-foreground">There are no pending submissions.</p>}
          </CardContent>
        </Card>
        ) : null}

        {section === "organizations" ? (
        <Card>
          <CardHeader>
            <CardTitle>Organizations and users ({organizationTrees.length})</CardTitle>
            <CardDescription>Each organization appears once, with its owner and members nested underneath.</CardDescription>
          </CardHeader>
          <CardContent className="space-y-3">
            {organizationTrees.map(({ org, members }) => (
              <details key={org.organization_id} className="group rounded-lg border">
                <summary className="flex cursor-pointer list-none flex-wrap items-center gap-3 p-3">
                  <ChevronDown className="size-4 shrink-0 transition-transform group-open:rotate-180" aria-hidden />
                  <span className="min-w-40 flex-1 font-semibold">{org.organization_name}</span>
                  <span className="text-xs text-muted-foreground">{members.length} users</span>
                  <Badge variant={org.subscription_status === "trial" || org.subscription_status === "active" ? "success" : "neutral"}>
                    {org.subscription_status === "trial" ? "Free trial" : org.subscription_status}
                  </Badge>
                  <span className="text-xs text-muted-foreground">Expires {date(org.expires_at)}</span>
                  <Button
                    size="sm"
                    variant="outline"
                    onClick={(event) => {
                      event.preventDefault();
                      setReason("");
                      setGrant({ id: org.organization_id, name: org.organization_name });
                    }}
                  >
                    Grant 28 days
                  </Button>
                </summary>
                <ul className="space-y-2 border-t bg-muted/20 p-3 pl-10">
                  {members.map(({ user, role }) => {
                    const isOwner = role === "owner";
                    return (
                      <li key={`${org.organization_id}-${user.user_id}`} className="flex flex-wrap items-center gap-x-4 gap-y-2 rounded-md bg-background px-3 py-2 text-sm">
                        <span className="min-w-36 font-medium">{user.full_name}</span>
                        <span className="text-muted-foreground">{user.email}</span>
                        {user.contact_phone ? <a className="text-primary underline" href={`tel:${user.contact_phone}`}>{user.contact_phone}</a> : <span className="text-muted-foreground">No mobile</span>}
                        <Badge variant="neutral">{isOwner ? "Owner" : role}</Badge>
                        <Badge variant={user.is_deleted ? "destructive" : user.is_active ? "success" : "neutral"}>
                          {user.is_deleted ? "Deleted" : user.is_active ? "Active" : "Disabled"}
                        </Badge>
                        {org.subscription_status === "trial" ? (
                          <Badge variant="warning" title={`Trial expires ${date(org.expires_at)}`}>Using free trial</Badge>
                        ) : null}
                        <span className="flex-1" />
                        {!user.is_deleted ? (
                          <Button
                            size="sm"
                            variant={user.is_active ? "destructive" : "outline"}
                            disabled={user.user_id === session.data?.user.id}
                            onClick={() => { setReason(""); setUserAction({ id: user.user_id, name: user.email, activate: !user.is_active }); }}
                          >
                            {user.is_active ? "Disable" : "Enable"}
                          </Button>
                        ) : null}
                      </li>
                    );
                  })}
                  {!members.length ? <li className="text-sm text-muted-foreground">No user accounts linked to this organization.</li> : null}
                  {members[0] ? (
                    <li className="pt-1 text-xs text-muted-foreground">
                      Owner contact: {org.owner_contact_phone ?? "Not provided"} · {org.member_count} total members · {org.activation_count} subscription activations
                    </li>
                  ) : null}
                </ul>
              </details>
            ))}
            {unassignedUsers.length ? (
              <details className="group rounded-lg border">
                <summary className="flex cursor-pointer list-none items-center gap-3 p-3 font-semibold">
                  <ChevronDown className="size-4 transition-transform group-open:rotate-180" aria-hidden />
                  Users without an organization ({unassignedUsers.length})
                </summary>
                <ul className="space-y-2 border-t bg-muted/20 p-3 pl-10">
                  {unassignedUsers.map((user) => (
                    <li key={user.user_id} className="flex flex-wrap items-center gap-3 bg-background px-3 py-2 text-sm">
                      <span className="font-medium">{user.full_name}</span>
                      <span>{user.email}</span>
                      {user.contact_phone ? <a className="text-primary underline" href={`tel:${user.contact_phone}`}>{user.contact_phone}</a> : <span className="text-muted-foreground">No mobile</span>}
                    </li>
                  ))}
                </ul>
              </details>
            ) : null}
            {!organizationTrees.length && !unassignedUsers.length ? <p className="text-sm text-muted-foreground">No organizations or users match your search.</p> : null}
          </CardContent>
        </Card>
        ) : null}

        {section === "audit" ? (
        <Card>
          <CardHeader>
            <CardTitle>Platform admin audit log</CardTitle>
            <CardDescription>Latest entries are shown first, with up to 25 entries per page.</CardDescription>
          </CardHeader>
          <CardContent>
            {audit.isError ? <FormError error={audit.error} /> : null}
            {audit.isPending ? <Skeleton className="h-24" /> : audit.data?.items.length ? (
              <ul className="divide-y">
                {audit.data.items.map((entry) => (
                  <li key={entry.id} className="py-2 text-sm">
                    <p className="font-medium">{entry.action.replaceAll("_", " ")} · {entry.organization_name ?? entry.target_user_id ?? "—"}</p>
                    <p className="text-xs text-muted-foreground">{entry.actor_email} · {date(entry.created_at)} · {entry.reason}</p>
                  </li>
                ))}
              </ul>
            ) : <p className="text-sm text-muted-foreground">No admin actions recorded.</p>}
            {audit.data ? (
              <div className="mt-4 border-t pt-3">
                <Pagination
                  page={auditPage + 1}
                  pageSize={25}
                  itemCount={audit.data.items.length}
                  totalItems={audit.data.total}
                  noun={audit.data.total === 1 ? "entry" : "entries"}
                  loading={audit.isFetching}
                  onPageChange={(nextPage) => setAuditPage(nextPage - 1)}
                />
              </div>
            ) : null}
          </CardContent>
        </Card>
        ) : null}

        {section === "referrals" ? (
          <>
        <Card>
          <CardHeader><CardTitle>Referral rewards</CardTitle><CardDescription>₹100 is accrued for each manually approved renewal after a referred organization&apos;s first activation.</CardDescription></CardHeader>
          <CardContent>
            {markRewardPaid.isError ? <div className="mb-3"><FormError error={markRewardPaid.error} /></div> : null}
            {rewards.length ? (() => {
              const paged = paginateRows(rewards, rewardsPage, DEFAULT_PAGE_SIZE);
              return (
                <div className="space-y-3">
                  <ul className="divide-y">
                    {paged.rows.map((reward) => (
                      <li key={reward.id} className="flex flex-wrap justify-between gap-2 py-3 text-sm">
                        <span>{reward.referrer_organization_name} · ₹{(reward.amount_paise / 100).toFixed(2)} · renewal payment {reward.payment_id}</span>
                        <div className="flex items-center gap-2">
                          <Badge variant={reward.status === "paid" ? "success" : "warning"}>{reward.status}</Badge>
                          {reward.status === "accrued" ? (
                            <Button size="sm" variant="outline" disabled={markRewardPaid.isPending} onClick={() => markRewardPaid.mutate(reward.id, { onSuccess: () => setAuditPage(0) })}>
                              Mark payout complete
                            </Button>
                          ) : null}
                        </div>
                      </li>
                    ))}
                  </ul>
                  <Pagination
                    page={paged.page}
                    pageSize={DEFAULT_PAGE_SIZE}
                    itemCount={paged.rows.length}
                    totalItems={paged.total}
                    onPageChange={setRewardsPage}
                  />
                </div>
              );
            })() : <p className="text-sm text-muted-foreground">No renewal rewards accrued yet.</p>}
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <CardTitle>Referral payouts due ({payoutsDue.length} users)</CardTitle>
            <CardDescription>Users who have ₹100 or more currently accrued and their payout details.</CardDescription>
          </CardHeader>
          <CardContent className="space-y-3 overflow-x-auto">
            {payoutsDue.length ? (() => {
              const paged = paginateRows(payoutsDue, payoutsPage, DEFAULT_PAGE_SIZE);
              return (
                <>
                  <table className="w-full min-w-[760px] text-left text-sm">
                    <thead className="border-b text-xs text-muted-foreground"><tr><th className="py-2">User / organization</th><th>Contact number</th><th>UPI ID</th><th>Amount due</th></tr></thead>
                    <tbody className="divide-y">
                      {paged.rows.map((payout) => (
                        <tr key={payout.organization_id}>
                          <td className="py-2"><strong>{payout.owner_name}</strong><br /><span className="text-xs text-muted-foreground">{payout.owner_email} · {payout.organization_name}</span></td>
                          <td>{payout.owner_contact_phone ? <a className="text-primary underline" href={`tel:${payout.owner_contact_phone}`}>{payout.owner_contact_phone}</a> : <span className="text-destructive">Missing</span>}</td>
                          <td>{payout.payout_upi_id ? <code>{payout.payout_upi_id}</code> : <span className="text-destructive">Missing</span>}</td>
                          <td className="font-semibold">₹{(payout.amount_paise / 100).toFixed(2)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                  <Pagination
                    page={paged.page}
                    pageSize={DEFAULT_PAGE_SIZE}
                    itemCount={paged.rows.length}
                    totalItems={paged.total}
                    onPageChange={setPayoutsPage}
                  />
                </>
              );
            })() : <p className="text-sm text-muted-foreground">No referral payouts are currently due.</p>}
          </CardContent>
        </Card>
          </>
        ) : null}
      </div>

      {section === "payments" ? (
      <Dialog
        open={decision !== null}
        title={`${decision?.action === "approve" ? "Approve payment for" : "Reject payment for"} ${decision?.organization ?? "organization"}?`}
        description={decision?.action === "approve"
          ? "Confirm only after manual verification. This activates or extends the subscription by 28 days."
          : "This will reject the submitted reference and leave the subscription unchanged. Enter a reason."}
        onClose={() => setDecision(null)}
      >
        {decision?.action === "reject" ? (
          <label className="grid gap-1 text-sm">
            Rejection reason
            <Input value={reason} onChange={(event) => setReason(event.target.value)} maxLength={500} />
          </label>
        ) : null}
        <FormError error={review.error} />
        <div className="flex justify-end gap-2">
          <Button variant="outline" disabled={review.isPending} onClick={() => setDecision(null)}>Cancel</Button>
          <Button
            variant={decision?.action === "reject" ? "destructive" : "default"}
            disabled={review.isPending || (decision?.action === "reject" && reason.trim().length < 3)}
            onClick={() => {
              if (!decision) return;
              review.mutate({ id: decision.id, decision: decision.action, note: reason.trim() }, {
                onSuccess: () => { setDecision(null); setAuditPage(0); },
              });
            }}
          >
            {review.isPending ? "Working…" : decision?.action === "approve" ? "Approve and activate" : "Reject reference"}
          </Button>
        </div>
      </Dialog>
      ) : null}
      {section === "import-reviews" ? (
      <Dialog
        open={templateDecision !== null}
        title={`${templateDecision?.status === "approved" ? "Approve review of" : "Reject"} ${templateDecision?.name ?? "custom format"}?`}
        description={templateDecision?.status === "approved"
          ? "This records that the format was reviewed and can be considered for native import support. It does not change import behavior."
          : "This records that the format was reviewed and rejected. Add an optional note for the record."}
        onClose={() => setTemplateDecision(null)}
      >
        <label className="grid gap-1 text-sm">
          Review note (optional)
          <Input value={reason} onChange={(event) => setReason(event.target.value)} maxLength={500} />
        </label>
        <FormError error={reviewImportTemplate.error} />
        <div className="flex justify-end gap-2">
          <Button variant="outline" disabled={reviewImportTemplate.isPending} onClick={() => setTemplateDecision(null)}>Cancel</Button>
          <Button
            variant={templateDecision?.status === "rejected" ? "destructive" : "default"}
            disabled={!templateDecision || reviewImportTemplate.isPending}
            onClick={() => {
              if (!templateDecision) return;
              reviewImportTemplate.mutate(
                { ...templateDecision, note: reason.trim() },
                { onSuccess: () => { setTemplateDecision(null); setAuditPage(0); } },
              );
            }}
          >
            {reviewImportTemplate.isPending ? "Saving…" : "Record review"}
          </Button>
        </div>
      </Dialog>
      ) : null}
      {section === "organizations" ? (
        <>
          <Dialog
            open={grant !== null}
            title={`Grant 28 days to ${grant?.name ?? "organization"}?`}
            description="This manually activates or extends this organization subscription. Enter a reason for the audit log."
            onClose={() => setGrant(null)}
          >
            <label className="grid gap-1 text-sm">Reason<Input value={reason} onChange={(event) => setReason(event.target.value)} maxLength={500} /></label>
            <FormError error={grantSubscription.error} />
            <div className="flex justify-end gap-2">
              <Button variant="outline" disabled={grantSubscription.isPending} onClick={() => setGrant(null)}>Cancel</Button>
              <Button disabled={!grant || reason.trim().length < 3 || grantSubscription.isPending} onClick={() => grant && grantSubscription.mutate({ organizationId: grant.id, reason: reason.trim() }, { onSuccess: () => { setGrant(null); setAuditPage(0); } })}>
                {grantSubscription.isPending ? "Working…" : "Grant 28 days"}
              </Button>
            </div>
          </Dialog>
          <Dialog
            open={userAction !== null}
            title={`${userAction?.activate ? "Enable" : "Disable"} ${userAction?.name ?? "user"}?`}
            description={userAction?.activate
              ? "This restores account access."
              : "This disables the account, revokes refresh sessions, and blocks future requests. Enter a reason."}
            onClose={() => setUserAction(null)}
          >
            <label className="grid gap-1 text-sm">Reason<Input value={reason} onChange={(event) => setReason(event.target.value)} maxLength={500} /></label>
            <FormError error={setUserActive.error} />
            <div className="flex justify-end gap-2">
              <Button variant="outline" disabled={setUserActive.isPending} onClick={() => setUserAction(null)}>Cancel</Button>
              <Button
                variant={userAction?.activate ? "default" : "destructive"}
                disabled={!userAction || reason.trim().length < 3 || setUserActive.isPending}
                onClick={() => userAction && setUserActive.mutate({ userId: userAction.id, is_active: userAction.activate, reason: reason.trim() }, { onSuccess: () => { setUserAction(null); setAuditPage(0); } })}
              >
                {setUserActive.isPending ? "Working…" : userAction?.activate ? "Enable account" : "Disable account"}
              </Button>
            </div>
          </Dialog>
        </>
      ) : null}
    </>
  );
}
