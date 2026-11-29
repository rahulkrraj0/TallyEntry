"use client";

import { zodResolver } from "@hookform/resolvers/zod";
import { MailPlus, Trash2 } from "lucide-react";
import { useState } from "react";
import { useForm } from "react-hook-form";

import { ConfirmDialog } from "@/components/dialogs/confirm-dialog";
import { EmptyState } from "@/components/feedback/empty-state";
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
import { FormField } from "@/features/auth/form-field";
import { inviteSchemaInput, type InviteValues } from "@/lib/auth/validation";
import type { Member } from "@/lib/api/schemas";
import { formatDate } from "@/lib/utils/format";

import { useChangeRole, useCreateInvite, useInvites, useMembers, useRemoveMember, useRevokeInvite } from "./api";

function InviteDialog({ open, onClose, canInviteAdmin }: { open: boolean; onClose: () => void; canInviteAdmin: boolean }) {
  const create = useCreateInvite();
  const {
    register,
    handleSubmit,
    reset,
    formState: { errors },
  } = useForm<InviteValues>({ resolver: zodResolver(inviteSchemaInput), defaultValues: { role: "member" } });

  function close() {
    reset();
    create.reset();
    onClose();
  }

  return (
    <Dialog open={open} onClose={close} title="Invite a team member" description="They get an email with a link that expires in 7 days.">
      <form noValidate className="space-y-4" onSubmit={handleSubmit((v) => create.mutate(v, { onSuccess: close }))}>
        <FormField id="invite-email" label="Email" error={errors.email?.message}>
          <Input id="invite-email" type="email" autoFocus aria-invalid={!!errors.email} {...register("email")} />
        </FormField>
        <FormField id="invite-role" label="Role" error={errors.role?.message}>
          <select id="invite-role" className="h-9 w-full rounded-md border border-input bg-surface px-3 text-sm" {...register("role")}>
            <option value="member">Member: can use the books</option>
            {canInviteAdmin ? <option value="admin">Admin: can also manage connectors and people</option> : null}
          </select>
        </FormField>
        <FormError error={create.error} />
        <div className="flex justify-end gap-2">
          <Button variant="outline" onClick={close} disabled={create.isPending}>
            Cancel
          </Button>
          <Button type="submit" disabled={create.isPending}>
            {create.isPending ? "Sending…" : "Send invitation"}
          </Button>
        </div>
      </form>
    </Dialog>
  );
}

export function TeamView() {
  const { data: session } = useSession();
  const members = useMembers();
  const myRole = session?.organization.role ?? "member";
  const isAdmin = myRole === "owner" || myRole === "admin";
  const invites = useInvites(isAdmin);
  const changeRole = useChangeRole();
  const remove = useRemoveMember();
  const revoke = useRevokeInvite();
  const [inviteOpen, setInviteOpen] = useState(false);
  const [toRemove, setToRemove] = useState<Member | null>(null);

  const canManage = (m: Member) =>
    m.user_id !== session?.user.id && m.role !== "owner" && (myRole === "owner" || (myRole === "admin" && m.role === "member"));

  return (
    <>
      <PageHeader
        title="Users & permissions"
        description={`People with access to ${session?.organization.name ?? "this organization"}.`}
        actions={
          isAdmin ? (
            <Button onClick={() => setInviteOpen(true)} disabled={!session?.user.email_verified} title={session?.user.email_verified ? undefined : "Verify your email first"}>
              <MailPlus /> Invite
            </Button>
          ) : null
        }
      />
      <div className="space-y-6">
        <Card>
          <CardHeader>
            <CardTitle>Members</CardTitle>
            <CardDescription>Owner: everything. Admin: connectors and people. Member: work with the books.</CardDescription>
          </CardHeader>
          <CardContent>
            {members.isPending ? (
              <Skeleton className="h-24" />
            ) : members.isError ? (
              <ErrorState error={members.error} onRetry={() => void members.refetch()} />
            ) : (
              <ul className="divide-y">
                {members.data.map((m) => (
                  <li key={m.user_id} className="flex flex-wrap items-center justify-between gap-3 py-3 first:pt-0 last:pb-0">
                    <div className="min-w-0">
                      <p className="truncate text-sm font-medium">
                        {m.full_name} {m.user_id === session?.user.id ? <span className="text-muted-foreground">(you)</span> : null}
                      </p>
                      <p className="truncate text-xs text-muted-foreground">{m.email}</p>
                    </div>
                    <div className="flex items-center gap-2">
                      {!m.email_verified ? <Badge variant="warning">Unverified</Badge> : null}
                      {m.mfa_enabled ? <Badge variant="success">2-step on</Badge> : null}
                      {myRole === "owner" && m.role !== "owner" && m.user_id !== session?.user.id ? (
                        <select
                          aria-label={`Role for ${m.full_name}`}
                          value={m.role}
                          disabled={changeRole.isPending}
                          onChange={(e) => changeRole.mutate({ userId: m.user_id, role: e.target.value as "admin" | "member" })}
                          className="h-8 rounded-md border border-input bg-surface px-2 text-xs"
                        >
                          <option value="admin">Admin</option>
                          <option value="member">Member</option>
                        </select>
                      ) : (
                        <Badge variant={m.role === "owner" ? "primary" : "neutral"} className="capitalize">
                          {m.role}
                        </Badge>
                      )}
                      {canManage(m) ? (
                        <Button variant="ghost" size="icon" aria-label={`Remove ${m.full_name}`} onClick={() => setToRemove(m)}>
                          <Trash2 />
                        </Button>
                      ) : null}
                    </div>
                  </li>
                ))}
              </ul>
            )}
            {changeRole.isError ? <div className="mt-3"><FormError error={changeRole.error} /></div> : null}
          </CardContent>
        </Card>

        {isAdmin ? (
          <Card>
            <CardHeader>
              <CardTitle>Pending invitations</CardTitle>
            </CardHeader>
            <CardContent>
              {invites.isPending ? (
                <Skeleton className="h-16" />
              ) : invites.isError ? (
                <ErrorState error={invites.error} onRetry={() => void invites.refetch()} />
              ) : invites.data.length === 0 ? (
                <EmptyState title="No pending invitations" />
              ) : (
                <ul className="divide-y">
                  {invites.data.map((invite) => (
                    <li key={invite.id} className="flex flex-wrap items-center justify-between gap-3 py-3 first:pt-0 last:pb-0">
                      <div className="min-w-0">
                        <p className="truncate text-sm font-medium">{invite.email}</p>
                        <p className="text-xs text-muted-foreground">
                          <span className="capitalize">{invite.role}</span> · expires {formatDate(invite.expires_at)}
                        </p>
                      </div>
                      <Button variant="outline" size="sm" disabled={revoke.isPending} onClick={() => revoke.mutate(invite.id)}>
                        Revoke
                      </Button>
                    </li>
                  ))}
                </ul>
              )}
            </CardContent>
          </Card>
        ) : null}
      </div>

      <InviteDialog open={inviteOpen} onClose={() => setInviteOpen(false)} canInviteAdmin={myRole === "owner"} />
      <ConfirmDialog
        open={toRemove !== null}
        title={`Remove ${toRemove?.full_name ?? "member"}?`}
        description="They lose access to this organization immediately. Their account is not deleted."
        confirmLabel="Remove"
        destructive
        pending={remove.isPending}
        error={remove.error}
        onClose={() => {
          setToRemove(null);
          remove.reset();
        }}
        onConfirm={() => toRemove && remove.mutate(toRemove.user_id, { onSuccess: () => setToRemove(null) })}
      />
    </>
  );
}
