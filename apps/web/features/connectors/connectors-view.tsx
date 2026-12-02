"use client";

import { Check, Copy, Download, PlugZap, Plus, RotateCw, ShieldOff, Trash2 } from "lucide-react";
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
import { useSession } from "@/features/auth/api";
import { FormError } from "@/features/auth/form-error";
import { FormField } from "@/features/auth/form-field";
import { formatDateTime } from "@/lib/utils/format";
import type { Connector, ConnectorCreated, PairingCodeIssued } from "@/lib/api/schemas";
import { formatRelative } from "@/lib/utils/format";

import {
  useConnectors,
  useCreateConnector,
  useDeleteConnector,
  useIssuePairingCode,
  useRevokeConnector,
  useConnectorLogs,
  useTestConnector,
} from "./api";

function RegisterDialog({ open, onClose }: { open: boolean; onClose: () => void }) {
  const create = useCreateConnector();
  const [name, setName] = useState("");
  const [problem, setProblem] = useState<string | null>(null);
  const [created, setCreated] = useState<ConnectorCreated | null>(null);
  const [copied, setCopied] = useState(false);

  function close() {
    setName("");
    setProblem(null);
    setCreated(null); // the token is dropped from memory when the dialog closes
    setCopied(false);
    create.reset();
    onClose();
  }

  return (
    <Dialog
      open={open}
      onClose={close}
      title={created ? "Connector registered" : "Register a connector"}
      description={created ? undefined : "Name the Windows computer that runs Tally, for example “Accounts PC”."}
    >
      {created ? (
        <div className="space-y-3">
          {created.pairing_code ? (
            <>
              <p className="text-sm">
                Enter this <strong>pairing code</strong> as <code className="font-mono text-xs">PairingCode</code> in the TallyEntry Bridge on that computer. It works <strong>once</strong>
                {created.pairing_expires_at ? ` and expires ${new Date(created.pairing_expires_at).toLocaleTimeString()}` : ""}. If it expires, create a new code for this connector.
              </p>
              <SecretBox value={created.pairing_code} label="Copy pairing code" copied={copied} onCopied={() => setCopied(true)} />
              <details className="text-sm">
                <summary className="cursor-pointer text-muted-foreground">Using other connector software? Show the device token</summary>
                <p className="my-2">Shown only once and cannot be recovered. Pairing the Bridge replaces this token.</p>
                <SecretBox value={created.device_token} label="Copy token" copied={false} onCopied={() => undefined} />
              </details>
            </>
          ) : (
            <>
              <p className="text-sm">
                Copy this device token into the TallyEntry connector on that computer. <strong>It is shown only once</strong> and cannot be recovered. If you lose it, register a new connector.
              </p>
              <SecretBox value={created.device_token} label="Copy token" copied={copied} onCopied={() => setCopied(true)} />
            </>
          )}
          <div className="flex justify-end">
            <Button onClick={close}>I have saved it</Button>
          </div>
        </div>
      ) : (
        <form
          noValidate
          className="space-y-4"
          onSubmit={(e) => {
            e.preventDefault();
            if (!name.trim()) return setProblem("Enter a name");
            setProblem(null);
            create.mutate(name.trim(), { onSuccess: setCreated });
          }}
        >
          <FormField id="connector-name" label="Connector name" error={problem ?? undefined}>
            <Input id="connector-name" value={name} onChange={(e) => setName(e.target.value)} maxLength={255} autoFocus />
          </FormField>
          <FormError error={create.error} />
          <div className="flex justify-end gap-2">
            <Button variant="outline" onClick={close} disabled={create.isPending}>
              Cancel
            </Button>
            <Button type="submit" disabled={create.isPending}>
              {create.isPending ? "Registering…" : "Register"}
            </Button>
          </div>
        </form>
      )}
    </Dialog>
  );
}

export function ConnectorsView() {
  const { data: session } = useSession();
  const connectors = useConnectors();
  const revoke = useRevokeConnector();
  const remove = useDeleteConnector();
  const issuePairingCode = useIssuePairingCode();
  const test = useTestConnector();
  const [registerOpen, setRegisterOpen] = useState(false);
  const [toRevoke, setToRevoke] = useState<Connector | null>(null);
  const [toDelete, setToDelete] = useState<Connector | null>(null);
  const [pairingFor, setPairingFor] = useState<Connector | null>(null);
  const [issuedCode, setIssuedCode] = useState<PairingCodeIssued | null>(null);
  const [copied, setCopied] = useState(false);
  const [logsFor, setLogsFor] = useState<Connector | null>(null);
  const logs = useConnectorLogs(logsFor?.id ?? null);

  const isAdmin = session?.organization.role === "owner" || session?.organization.role === "admin";
  const verified = session?.user.email_verified ?? false;

  return (
    <>
      <PageHeader
        title="Tally connector"
        description="The TallyEntry connector runs on the Windows computer with Tally and links it to this workspace. Your browser never talks to Tally directly."
        actions={
          <>
            <Button asChild variant="outline">
              <a href="/bridge/TallyEntryBridge-Setup-1.0.7-background.exe" download>
                <Download /> Download Bridge
              </a>
            </Button>
            <Button variant="outline" onClick={() => void connectors.refetch()} disabled={connectors.isFetching}>
              Refresh status
            </Button>
            {isAdmin ? (
              <Button onClick={() => setRegisterOpen(true)} disabled={!verified} title={verified ? undefined : "Verify your email first"}>
                <Plus /> Register connector
              </Button>
            ) : null}
          </>
        }
      />
      <div className="space-y-4">
        <p className="text-xs text-muted-foreground">
          Install the Bridge on the Windows computer that runs Tally. This installer supports 64-bit Windows 8.1 and Windows 10.
        </p>
        {test.isSuccess ? <p role="status" className="text-sm text-success">{test.data.message} ({test.data.company_count} companies)</p> : null}
        {test.isError ? <FormError error={test.error} /> : null}
        <p className="text-xs text-muted-foreground">
          Status refreshes every 15 seconds. Connection tests refresh company discovery, and up to 100 recent connection events are retained. Tally version details are not exposed by the connector API.
        </p>
        {connectors.isPending ? (
          <Skeleton className="h-24" />
        ) : connectors.isError ? (
          <ErrorState error={connectors.error} onRetry={() => void connectors.refetch()} />
        ) : connectors.data.length === 0 ? (
          <EmptyState
            title="No connector registered"
            description={isAdmin ? "Register one, then enter its token in the connector app on the Tally computer." : "Ask an admin to register a connector."}
          />
        ) : (
          <ul className="grid gap-3">
            {connectors.data.map((c) => (
              <li key={c.id}>
                <Card>
                  <CardContent className="flex flex-wrap items-center justify-between gap-4 p-5">
                    <div className="flex min-w-0 gap-3">
                      <div className="flex size-9 shrink-0 items-center justify-center rounded-md bg-accent text-accent-foreground">
                        <PlugZap className="size-4" aria-hidden />
                      </div>
                      <div className="min-w-0">
                        <p className="truncate text-sm font-semibold">{c.name}</p>
                        <p className="font-mono text-[11px] text-muted-foreground">ID {c.id}</p>
                        <p className="text-xs text-muted-foreground">Last heartbeat {formatRelative(c.last_seen_at)}</p>
                      </div>
                    </div>
                    <div className="flex items-center gap-2">
                      {c.revoked ? (
                        <Badge variant="destructive">Revoked</Badge>
                      ) : (
                        <Badge variant={c.online ? "success" : "destructive"}>{c.online ? "Online" : "Offline"}</Badge>
                      )}
                      {isAdmin && !c.revoked ? (
                        <>
                          <Button variant="outline" size="sm" disabled={test.isPending || !c.online} onClick={() => test.mutate(c.id)}>
                            {test.isPending ? "Testing…" : "Test connection"}
                          </Button>
                          <Button
                            variant="outline"
                            size="sm"
                            disabled={!verified || issuePairingCode.isPending}
                            title={verified ? "Create a one-time code to re-pair this connector" : "Verify your email first"}
                            onClick={() => {
                              setPairingFor(c);
                              setIssuedCode(null);
                              setCopied(false);
                              issuePairingCode.reset();
                            }}
                          >
                            <RotateCw className="size-3.5" /> Re-pair
                          </Button>
                          <Button variant="outline" size="sm" onClick={() => setToRevoke(c)}>
                            <ShieldOff className="size-3.5" /> Revoke
                          </Button>
                        </>
                      ) : null}
                      {isAdmin && c.revoked ? (
                        <Button variant="outline" size="sm" onClick={() => setToDelete(c)}>
                          <Trash2 className="size-3.5" /> Delete
                        </Button>
                      ) : null}
                      <Button variant="outline" size="sm" onClick={() => setLogsFor(c)}>Logs</Button>
                    </div>
                  </CardContent>
                </Card>
              </li>
            ))}
          </ul>
        )}
      </div>

      <RegisterDialog open={registerOpen} onClose={() => setRegisterOpen(false)} />
      <Dialog open={logsFor !== null} onClose={() => setLogsFor(null)} title={`Connection history: ${logsFor?.name ?? ""}`} description="Recent connector connection, pairing, and test events. Up to 100 events are retained.">
        {logs.isPending ? <Skeleton className="h-28" /> : logs.isError ? <FormError error={logs.error} /> : logs.data.length === 0 ? (
          <p className="text-sm text-muted-foreground">No connection events recorded yet.</p>
        ) : (
          <ul className="max-h-80 space-y-2 overflow-y-auto">
            {logs.data.map((event, index) => (
              <li key={`${event.occurred_at}-${index}`} className="rounded-md border p-3">
                <p className="text-sm font-medium">{event.event.replaceAll("_", " ")}</p>
                <p className="text-xs text-muted-foreground">{formatDateTime(event.occurred_at)}{event.message ? ` · ${event.message}` : ""}</p>
              </li>
            ))}
          </ul>
        )}
      </Dialog>
      <Dialog
        open={pairingFor !== null}
        onClose={() => {
          setPairingFor(null);
          setIssuedCode(null);
          setCopied(false);
          issuePairingCode.reset();
        }}
        title={issuedCode ? "New pairing code" : `Re-pair ${pairingFor?.name ?? "connector"}?`}
        description={issuedCode ? undefined : "This creates a one-time code for this existing connector. The old device credential will stop working after the Bridge pairs again."}
      >
        {issuedCode ? (
          <div className="space-y-3">
            <p className="text-sm">
              Stop the Bridge on the Tally PC, back up and move its <code className="font-mono text-xs">device.cred</code> file, then set this code as <code className="font-mono text-xs">PairingCode</code> in its <code className="font-mono text-xs">appsettings.json</code> before restarting. The code works once and expires{" "}
              {new Date(issuedCode.pairing_expires_at).toLocaleTimeString()}.
            </p>
            <SecretBox value={issuedCode.pairing_code} label="Copy pairing code" copied={copied} onCopied={() => setCopied(true)} />
            <p className="text-xs text-muted-foreground">
              On Windows, the default data folder is <code className="font-mono">C:\ProgramData\TallyEntry\Bridge</code>. Move only <code className="font-mono">device.cred</code>; keep <code className="font-mono">jobs.json</code> and <code className="font-mono">outbox.json</code>.
            </p>
            <div className="flex justify-end">
              <Button onClick={() => {
                setPairingFor(null);
                setIssuedCode(null);
                setCopied(false);
              }}>Done</Button>
            </div>
          </div>
        ) : (
          <div className="space-y-4">
            <p className="text-sm">
              Use this if the Bridge reports that its saved device credentials were revoked or replaced. The current connector remains the same; its token is replaced when the Bridge pairs.
            </p>
            {issuePairingCode.isError ? <FormError error={issuePairingCode.error} /> : null}
            <div className="flex justify-end gap-2">
              <Button variant="outline" onClick={() => setPairingFor(null)} disabled={issuePairingCode.isPending}>Cancel</Button>
              <Button
                disabled={issuePairingCode.isPending || !verified}
                onClick={() => pairingFor && issuePairingCode.mutate(pairingFor.id, { onSuccess: setIssuedCode })}
              >
                {issuePairingCode.isPending ? "Generating…" : "Generate pairing code"}
              </Button>
            </div>
          </div>
        )}
      </Dialog>
      <ConfirmDialog
        open={toRevoke !== null}
        title={`Revoke ${toRevoke?.name ?? "connector"}?`}
        description="The connector is disconnected now and can never sign in again. Companies linked to it cannot be used until you register a new connector and discover them again."
        confirmLabel="Revoke connector"
        destructive
        pending={revoke.isPending}
        error={revoke.error}
        onClose={() => {
          setToRevoke(null);
          revoke.reset();
        }}
        onConfirm={() => toRevoke && revoke.mutate(toRevoke.id, { onSuccess: () => setToRevoke(null) })}
      />
      <ConfirmDialog
        open={toDelete !== null}
        title={`Delete ${toDelete?.name ?? "connector"}?`}
        description="This permanently removes the revoked connector from TallyEntry. You cannot undo this action."
        confirmLabel="Delete connector"
        destructive
        pending={remove.isPending}
        error={remove.error}
        onClose={() => {
          setToDelete(null);
          remove.reset();
        }}
        onConfirm={() => {
          if (!toDelete) return;
          remove.mutate(toDelete.id, {
            onSuccess: () => {
              setToDelete(null);
              remove.reset();
            },
          });
        }}
      />
    </>
  );
}

function SecretBox({ value, label, copied, onCopied }: { value: string; label: string; copied: boolean; onCopied: () => void }) {
  return (
    <div className="flex items-center gap-2 rounded-md border bg-muted/40 p-2">
      <code className="min-w-0 flex-1 break-all font-mono text-xs">{value}</code>
      <Button size="icon" variant="outline" aria-label={label} onClick={() => void navigator.clipboard?.writeText(value).then(onCopied)}>
        {copied ? <Check /> : <Copy />}
      </Button>
    </div>
  );
}
