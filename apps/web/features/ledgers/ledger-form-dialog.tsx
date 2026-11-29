"use client";

import { zodResolver } from "@hookform/resolvers/zod";
import { useEffect, useState } from "react";
import { useForm } from "react-hook-form";

import { Button } from "@/components/ui/button";
import { Dialog } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { FormError } from "@/features/auth/form-error";
import { FormField } from "@/features/auth/form-field";
import type { MutationResult } from "@/lib/api/schemas";
import { useCreateCatalogMaster } from "@/features/accounting/catalog-api";

import { useCreateLedger, useUpdateLedger } from "./api";
import { createBody, ledgerFormSchema, updateBody, type LedgerFormValues } from "./form-schema";
import type { Ledger } from "./normalize";

const EMPTY: LedgerFormValues = { name: "", parent_group: "", opening_balance: "" };
const CREATE_GROUP_OPTION = "__create_group__";

export function LedgerFormDialog({
  companyId,
  ledger,
  open,
  groups,
  groupsLoading,
  groupsError,
  initialName,
  initialGroup,
  onClose,
  onResult,
  onCreated,
}: {
  companyId: string;
  /** null = create, a ledger = edit */
  ledger: Ledger | null;
  open: boolean;
  groups: string[];
  groupsLoading: boolean;
  groupsError: Error | null;
  initialName?: string;
  initialGroup?: string;
  onClose: () => void;
  onResult: (result: MutationResult, what: string) => void;
  onCreated?: (name: string) => void;
}) {
  const create = useCreateLedger(companyId);
  const createGroup = useCreateCatalogMaster(companyId);
  const update = useUpdateLedger(companyId);
  const mutation = ledger ? update : create;
  const [creatingGroup, setCreatingGroup] = useState(false);
  const [groupName, setGroupName] = useState("");
  const [groupParent, setGroupParent] = useState("");
  const [createdGroups, setCreatedGroups] = useState<string[]>([]);
  const selectableGroups = [...new Set([...groups, ...createdGroups, ...(ledger ? [ledger.parentGroup] : [])])];
  const {
    register,
    handleSubmit,
    reset,
    setValue,
    watch,
    formState: { errors },
  } = useForm<LedgerFormValues>({ resolver: zodResolver(ledgerFormSchema), defaultValues: EMPTY });

  useEffect(() => {
    if (open) {
      reset(ledger
        ? { name: ledger.name, parent_group: ledger.parentGroup, opening_balance: ledger.openingBalance }
        : { ...EMPTY, name: initialName ?? "", parent_group: groups.includes(initialGroup ?? "") ? initialGroup ?? "" : "" });
      create.reset();
      createGroup.reset();
      update.reset();
      setCreatingGroup(false);
      setGroupName("");
      setGroupParent("");
      setCreatedGroups([]);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps -- reset only when the dialog opens for a (different) ledger
  }, [open, ledger]);

  function submit(values: LedgerFormValues) {
    const done = (what: string) => ({
      onSuccess: (result: MutationResult) => {
        onResult(result, what);
        if (!ledger && result.status === "SUCCEEDED") onCreated?.(values.name.trim());
        onClose();
      },
    });
    if (!ledger) return create.mutate(createBody(values), done(`Create ledger “${values.name.trim()}”`));
    const body = updateBody(ledger, values);
    if (Object.keys(body).length === 0) return onClose(); // nothing changed, nothing to send
    update.mutate({ id: ledger.id, body }, done(`Update ledger “${ledger.name}”`));
  }

  function submitGroup() {
    const name = groupName.trim();
    if (!name) return;
    createGroup.mutate(
      { endpoint: "groups", body: { name, parent: groupParent } },
      {
        onSuccess: (result) => {
          onResult(result, `Create group "${name}"`);
          if (result.status !== "SUCCEEDED") return;
          setCreatedGroups((current) => [...current, name]);
          setValue("parent_group", name, { shouldDirty: true, shouldValidate: true });
          setCreatingGroup(false);
          setGroupName("");
        },
      },
    );
  }

  return (
    <Dialog
      open={open}
      onClose={onClose}
      title={ledger ? "Edit ledger" : "New ledger"}
      description="Saved straight to Tally. Group names must match an existing Tally group."
    >
      <form noValidate className="space-y-4" onSubmit={handleSubmit(submit)}>
        <FormField id="l-name" label="Ledger name" error={errors.name?.message}>
          <Input id="l-name" autoFocus aria-invalid={!!errors.name} {...register("name")} />
        </FormField>
        <FormField id="l-group" label="Under group" error={errors.parent_group?.message}>
          <select
            id="l-group"
            className="h-9 w-full rounded-md border border-input bg-background px-3 text-sm"
            aria-invalid={!!errors.parent_group}
            value={creatingGroup ? CREATE_GROUP_OPTION : watch("parent_group")}
            onChange={(event) => {
              if (event.target.value === CREATE_GROUP_OPTION) {
                setCreatingGroup(true);
                setGroupName("");
              } else {
                setCreatingGroup(false);
                setValue("parent_group", event.target.value, { shouldDirty: true, shouldValidate: true });
              }
            }}
            disabled={groupsLoading}
          >
            <option value="">Select an existing Tally group</option>
            {selectableGroups.map((g) => (
              <option key={g} value={g}>{g}</option>
            ))}
            {!ledger ? <option value={CREATE_GROUP_OPTION}>Create new group…</option> : null}
          </select>
        </FormField>
        {!ledger && creatingGroup ? (
          <div className="space-y-2">
            <div className="space-y-2 rounded-md border p-3">
              <p className="text-sm font-medium">Create group first</p>
              <Input aria-label="New group name" autoFocus value={groupName} onChange={(event) => setGroupName(event.target.value)} maxLength={255} placeholder="Group name" />
              <label className="grid gap-1 text-xs text-muted-foreground">
                Under group
                <select className="h-9 rounded-md border border-input bg-background px-3 text-sm text-foreground" value={groupParent} onChange={(event) => setGroupParent(event.target.value)}>
                  <option value="">Primary (top-level)</option>
                  {groups.filter((group) => group.toLowerCase() !== "primary").map((group) => <option key={group} value={group}>{group}</option>)}
                </select>
              </label>
              <div className="flex justify-end gap-2">
                <Button type="button" size="sm" variant="outline" onClick={() => setCreatingGroup(false)} disabled={createGroup.isPending}>Cancel</Button>
                <Button type="button" size="sm" onClick={submitGroup} disabled={!groupName.trim() || createGroup.isPending}>
                  {createGroup.isPending ? "Creating…" : "Create and select"}
                </Button>
              </div>
              <FormError error={createGroup.error} />
            </div>
          </div>
        ) : null}
        <FormField id="l-balance" label="Opening balance" error={errors.opening_balance?.message} hint="Leave empty for 0. Use a minus sign for the opposite side.">
          <Input id="l-balance" inputMode="decimal" className="num" aria-invalid={!!errors.opening_balance} {...register("opening_balance")} />
        </FormField>
        <p className="text-xs text-muted-foreground">
          Choose a group that already exists in this Tally company. Tally may refuse deletion if the ledger is in use.
        </p>
        <FormError error={groupsError} />
        <FormError error={mutation.error} />
        <div className="flex justify-end gap-2">
          <Button variant="outline" onClick={onClose} disabled={mutation.isPending}>
            Cancel
          </Button>
          <Button type="submit" disabled={mutation.isPending || groupsLoading || createGroup.isPending}>
            {mutation.isPending ? "Saving to Tally…" : ledger ? "Save changes" : "Create ledger"}
          </Button>
        </div>
      </form>
    </Dialog>
  );
}
