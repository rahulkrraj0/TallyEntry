"use client";

import { ChevronDown } from "lucide-react";
import { useMemo, useState } from "react";

import { ErrorState } from "@/components/feedback/error-state";
import { PageHeader } from "@/components/layout/page-header";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Dialog } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import { useSession } from "@/features/auth/api";
import { FormError } from "@/features/auth/form-error";
import {
  useAdminAudit,
  useAdminImportTemplateReviews,
  useAdminOverview,
  useGrantSubscription,
  useMarkRewardPaid,
  useReviewPayment,
  useReviewImportTemplate,
  useSetUserActive,
} from "./api";

function date(value: string | null): string {
  return value ? new Intl.DateTimeFormat(undefined, { dateStyle: "medium" }).format(new Date(value)) : "—";
}

export function PlatformAdminView() {
  const session = useSession();
  const isAdmin = session.data?.user.is_platform_admin === true;
  const overview = useAdminOverview(isAdmin);
  const [auditPage, setAuditPage] = useState(0);
  const audit = useAdminAudit(isAdmin, auditPage);
  const templateReviews = useAdminImportTemplateReviews(isAdmin);
  const review = useReviewPayment();
  const reviewImportTemplate = useReviewImportTemplate();
  const markRewardPaid = useMarkRewardPaid();
  const grantSubscription = useGrantSubscription();
  const setUserActive = useSetUserActive();
  const [search, setSearch] = useState("");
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
  if (overview.isPending) return <Skeleton className="h-64" />;
  if (overview.isError) return <ErrorState error={overview.error} onRetry={() => void overview.refetch()} />;

  const pendingPayments = overview.data.payments.filter((payment) => payment.status === "pending");
  const rewards = overview.data.referral_rewards;
  const payoutsDue = overview.data.payouts_due;

  return (
    <>
      <PageHeader title="Platform administration" description="Review subscriptions, organizations, users, and referral rewards. Verify demo payment references manually; this page does not confirm real payment." />
      <div className="space-y-5">
        <Input aria-label="Search users and organizations" placeholder="Search organization, owner, or user" value={search} onChange={(event) => setSearch(event.target.value)} />
        {review.isError ? <FormError error={review.error} /> : null}
        {templateReviews.isError ? <FormError error={templateReviews.error} /> : null}
        {reviewImportTemplate.isError ? <FormError error={reviewImportTemplate.error} /> : null}
        {grantSubscription.isError ? <FormError error={grantSubscription.error} /> : null}
        {setUserActive.isError ? <FormError error={setUserActive.error} /> : null}
        <Card>
          <CardHeader>
            <CardTitle>Custom formats awaiting review ({templateReviews.data?.length ?? 0})</CardTitle>
            <CardDescription>
              Formats enter this queue after 11 distinct imports have successfully posted to Tally. Approval records an admin review; it does not automatically change supported parsers.
            </CardDescription>
          </CardHeader>
          <CardContent>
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
              <div className="mt-4 flex flex-wrap items-center justify-between gap-3 border-t pt-3">
                <p className="text-xs text-muted-foreground">
                  {audit.data.total === 0
                    ? "0 entries"
                    : `Showing ${audit.data.offset + 1}–${audit.data.offset + audit.data.items.length} of ${audit.data.total}`}
                </p>
                <div className="flex items-center gap-2">
                  <Button size="sm" variant="outline" disabled={auditPage === 0 || audit.isFetching} onClick={() => setAuditPage((page) => page - 1)}>
                    Previous
                  </Button>
                  <span className="text-xs text-muted-foreground">
                    Page {auditPage + 1} of {Math.max(1, Math.ceil(audit.data.total / 25))}
                  </span>
                  <Button
                    size="sm"
                    variant="outline"
                    disabled={audit.isFetching || audit.data.offset + audit.data.items.length >= audit.data.total}
                    onClick={() => setAuditPage((page) => page + 1)}
                  >
                    Next
                  </Button>
                </div>
              </div>
            ) : null}
          </CardContent>
        </Card>

        <Card>
          <CardHeader><CardTitle>Referral rewards</CardTitle><CardDescription>₹100 is accrued for each manually approved renewal after a referred organization&apos;s first activation.</CardDescription></CardHeader>
          <CardContent>
            {markRewardPaid.isError ? <div className="mb-3"><FormError error={markRewardPaid.error} /></div> : null}
            {rewards.length ? (
              <ul className="divide-y">
                {rewards.map((reward) => (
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
            ) : <p className="text-sm text-muted-foreground">No renewal rewards accrued yet.</p>}
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <CardTitle>Referral payouts due ({payoutsDue.length} users)</CardTitle>
            <CardDescription>Users who have ₹100 or more currently accrued and their payout details.</CardDescription>
          </CardHeader>
          <CardContent className="overflow-x-auto">
            {payoutsDue.length ? (
              <table className="w-full min-w-[760px] text-left text-sm">
                <thead className="border-b text-xs text-muted-foreground"><tr><th className="py-2">User / organization</th><th>Contact number</th><th>UPI ID</th><th>Amount due</th></tr></thead>
                <tbody className="divide-y">
                  {payoutsDue.map((payout) => (
                    <tr key={payout.organization_id}>
                      <td className="py-2"><strong>{payout.owner_name}</strong><br /><span className="text-xs text-muted-foreground">{payout.owner_email} · {payout.organization_name}</span></td>
                      <td>{payout.owner_contact_phone ? <a className="text-primary underline" href={`tel:${payout.owner_contact_phone}`}>{payout.owner_contact_phone}</a> : <span className="text-destructive">Missing</span>}</td>
                      <td>{payout.payout_upi_id ? <code>{payout.payout_upi_id}</code> : <span className="text-destructive">Missing</span>}</td>
                      <td className="font-semibold">₹{(payout.amount_paise / 100).toFixed(2)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            ) : <p className="text-sm text-muted-foreground">No referral payouts are currently due.</p>}
          </CardContent>
        </Card>
      </div>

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
  );
}
