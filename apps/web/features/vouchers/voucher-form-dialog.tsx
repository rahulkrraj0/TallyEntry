"use client";

import { zodResolver } from "@hookform/resolvers/zod";
import { Plus, Trash2 } from "lucide-react";
import { useEffect, useState } from "react";
import { useFieldArray, useForm } from "react-hook-form";
import { useQuery } from "@tanstack/react-query";

import { Button } from "@/components/ui/button";
import { Dialog } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { FormError } from "@/features/auth/form-error";
import { FormField } from "@/features/auth/form-field";
import { CatalogMasterDialog } from "@/features/accounting/catalog-master-dialog";
import { LedgerFormDialog } from "@/features/ledgers/ledger-form-dialog";
import { useLedgerGroups } from "@/features/ledgers/api";
import { apiRequest } from "@/lib/api/client";
import type { MutationResult } from "@/lib/api/schemas";
import type { Control, UseFormRegister } from "react-hook-form";
import { z } from "zod";

import { useBatchSuggestions, useCreateVoucher, useUpdateVoucher, type VoucherDetail } from "./api";
import { createBody, populatedBillAllocations, voucherFormSchema, VOUCHER_TYPES, type VoucherFormValues } from "./form-schema";

const today = () => new Date().toISOString().slice(0, 10);
const CREATE_STOCK_ITEM_OPTION = "__create_stock_item__";
const CREATE_BATCH_OPTION = "__create_batch__";

const EMPTY_LINE = { ledger: "", amount: "", is_debit: true, is_party: false, bill_ref: "", bill_allocations: [] };
const EMPTY_INVENTORY_LINE = { stock_item: "", godown: "", batch_name: "", accounting_ledger: "", quantity: "", unit: "", rate: "", amount: "", direction: "out" as const };
const EMPTY: VoucherFormValues = {
  voucher_type: "",
  date: today(),
  reference: "",
  voucher_number: "",
  supplier_reference: "",
  narration: "",
  auto_number: true,
  lines: [
    { ...EMPTY_LINE, is_debit: true },
    { ...EMPTY_LINE, is_debit: false },
  ],
  inventory: [],
};

function BillAllocationFields({
  control,
  register,
  lineIndex,
}: {
  control: Control<VoucherFormValues>;
  register: UseFormRegister<VoucherFormValues>;
  lineIndex: number;
}) {
  const { fields, append, remove } = useFieldArray({
    control,
    name: `lines.${lineIndex}.bill_allocations`,
  });

  return (
    <div className="space-y-2 border-t pt-2">
      <div className="flex items-center justify-between">
        <p className="text-xs font-medium text-muted-foreground">Bill allocations</p>
        <Button type="button" variant="outline" size="sm" onClick={() => append({ name: "", bill_type: "New Ref", amount: "" })}>
          Add allocation
        </Button>
      </div>
      {fields.map((field, allocationIndex) => (
        <div key={field.id} className="grid gap-2 sm:grid-cols-[1fr_1fr_1fr_auto]">
          <Input aria-label="Bill reference" placeholder="Bill reference" {...register(`lines.${lineIndex}.bill_allocations.${allocationIndex}.name`)} />
          <Input aria-label="Bill type" placeholder="Bill type (e.g. Agst Ref)" {...register(`lines.${lineIndex}.bill_allocations.${allocationIndex}.bill_type`)} />
          <Input aria-label="Allocation amount" placeholder="Allocation amount" inputMode="decimal" {...register(`lines.${lineIndex}.bill_allocations.${allocationIndex}.amount`)} />
          <Button type="button" variant="ghost" size="icon" title="Remove allocation" onClick={() => remove(allocationIndex)}>
            <Trash2 className="size-3.5 text-muted-foreground" />
          </Button>
        </div>
      ))}
    </div>
  );
}

/** Pick a sensible default accounting ledger for a newly added stock item line. */
function defaultInventoryAccountingLedger(ledgers: string[], direction: "in" | "out"): string {
  const preferred =
    direction === "in"
      ? ["purchase account", "purchase accounts", "purchase"]
      : ["sales account", "sales accounts", "sales"];
  for (const name of preferred) {
    const exact = ledgers.find((ledger) => ledger.trim().toLowerCase() === name);
    if (exact) return exact;
  }
  const keyword = direction === "in" ? "purchase" : "sales";
  return ledgers.find((ledger) => ledger.toLowerCase().includes(keyword)) ?? "";
}

/** Map URL path segments to their default voucher type. */
const FAMILY_DEFAULTS: Record<string, string> = {
  sales: "Sales",
  purchases: "Purchase",
  payments: "Payment",
  receipts: "Receipt",
  contras: "Contra",
  journals: "Journal",
  "credit-notes": "Credit Note",
  "debit-notes": "Debit Note",
};

export function VoucherFormDialog({
  companyId,
  family,
  voucher = null,
  open,
  ledgers,
  onClose,
  onResult,
}: {
  companyId: string;
  /** The URL family segment (e.g. "sales"), or null for the generic /vouchers endpoint. */
  family: string | null;
  voucher?: VoucherDetail | null;
  open: boolean;
  /** All ledger names in this company, for the autocomplete datalist. */
  ledgers: string[];
  onClose: () => void;
  onResult: (result: MutationResult, what: string) => void;
}) {
  const create = useCreateVoucher(companyId);
  const update = useUpdateVoucher(companyId);
  const ledgerGroups = useLedgerGroups(open && !voucher ? companyId : null);
  const stockItems = useQuery({
    queryKey: ["companies", companyId, "stock-items"],
    enabled: open,
    queryFn: ({ signal }) => apiRequest(
      `/companies/${companyId}/stock-items?limit=1000`,
      z.object({ items: z.array(z.object({ name: z.string(), unit: z.string().optional() })) }),
      { signal },
    ),
  });
  const godowns = useQuery({
    queryKey: ["companies", companyId, "godowns"],
    enabled: open,
    queryFn: ({ signal }) => apiRequest(
      `/companies/${companyId}/godowns?limit=1000`,
      z.object({ items: z.array(z.object({ name: z.string() })) }),
      { signal },
    ),
  });
  const units = useQuery({
    queryKey: ["companies", companyId, "units"],
    enabled: open,
    queryFn: ({ signal }) => apiRequest(
      `/companies/${companyId}/units?limit=1000`,
      z.object({ items: z.array(z.object({ name: z.string() })) }),
      { signal },
    ),
  });
  const mutation = voucher ? update : create;
  const [ledgerCreateTarget, setLedgerCreateTarget] = useState<number | null>(null);
  const [catalogCreateTarget, setCatalogCreateTarget] = useState<{
    endpoint: "stock-items" | "godowns" | "units";
    index: number;
  } | null>(null);
  const [batchCreateIndex, setBatchCreateIndex] = useState<number | null>(null);
  const defaultType = voucher?.voucher_type ?? (family ? FAMILY_DEFAULTS[family] ?? "" : "");

  const {
    register,
    handleSubmit,
    reset,
    control,
    watch,
    setValue,
    formState: { errors },
  } = useForm<VoucherFormValues>({
    resolver: zodResolver(voucherFormSchema),
    defaultValues: { ...EMPTY, voucher_type: defaultType },
  });

  const { fields, append, remove } = useFieldArray({ control, name: "lines" });
  const inventoryFields = useFieldArray({ control, name: "inventory" });
  const lines = watch("lines");
  const inventory = watch("inventory");
  const batchSuggestions = useBatchSuggestions(companyId, open && inventory.length > 0);
  const selectedVoucherType = watch("voucher_type");
  const isPurchaseVoucher = selectedVoucherType.toLowerCase().startsWith("purchase");
  const autoNumber = watch("auto_number");

  useEffect(() => {
    if (open) {
      reset(voucher ? {
        ...EMPTY,
        voucher_type: voucher.voucher_type,
        date: voucher.date ?? today(),
        reference: voucher.reference,
        voucher_number: voucher.voucher_type.toLowerCase().startsWith("purchase") ? voucher.number : "",
        supplier_reference: voucher.voucher_type.toLowerCase().startsWith("purchase") ? voucher.reference : "",
        narration: voucher.narration,
        auto_number: !voucher.voucher_type.toLowerCase().startsWith("purchase"),
        lines: voucher.entries.map((entry) => ({
          ledger: entry.ledger,
          amount: entry.amount,
          is_debit: entry.side === "Dr",
          is_party: entry.ledger === voucher.party,
          bill_ref: "",
          bill_allocations: populatedBillAllocations(entry.bill_allocations),
        })),
        inventory: voucher.inventory.map((line) => ({
          stock_item: line.stock_item,
          godown: line.godown,
          batch_name: line.batch_name,
          accounting_ledger: line.accounting_ledger,
          quantity: line.quantity,
          unit: line.unit,
          rate: line.rate,
          amount: line.amount,
          direction: line.direction,
        })),
      } : { ...EMPTY, voucher_type: defaultType, date: today() });
      create.reset();
      update.reset();
      setLedgerCreateTarget(null);
      setCatalogCreateTarget(null);
      setBatchCreateIndex(null);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, voucher]);

  const inventoryDrTotal = inventory.reduce((sum, line) =>
    sum + (line.accounting_ledger?.trim() && line.direction === "in" ? Number(line.amount) || 0 : 0), 0);
  const inventoryCrTotal = inventory.reduce((sum, line) =>
    sum + (line.accounting_ledger?.trim() && line.direction === "out" ? Number(line.amount) || 0 : 0), 0);
  const unmappedInventoryTotal = inventory.reduce((sum, line) =>
    sum + (!line.accounting_ledger?.trim() ? Number(line.amount) || 0 : 0), 0);
  const hasMappedInventory = inventory.some((line) => Boolean(line.accounting_ledger?.trim()));
  const drTotal = lines.reduce((s, l) => s + (l.is_debit ? Number(l.amount) || 0 : 0), 0) + inventoryDrTotal;
  const crTotal = lines.reduce((s, l) => s + (!l.is_debit ? Number(l.amount) || 0 : 0), 0) + inventoryCrTotal;
  const balanced = Math.abs(drTotal - crTotal) < 0.0001;

  function recalculateInventoryAmount(index: number, field: "quantity" | "rate", value: string) {
    const line = inventory[index];
    const quantity = Number(field === "quantity" ? value : line?.quantity);
    const rate = Number(field === "rate" ? value : line?.rate);
    if (!Number.isFinite(quantity) || quantity <= 0 || !Number.isFinite(rate) || rate < 0) return;
    setValue(`inventory.${index}.amount`, (quantity * rate).toFixed(2), { shouldDirty: true, shouldValidate: true });
  }

  function submit(values: VoucherFormValues) {
    const body = createBody(values);
    const onSuccess = (result: MutationResult) => {
      onResult(result, `${voucher ? "Update" : "Create"} ${values.voucher_type} voucher`);
      onClose();
    };
    if (voucher) update.mutate({ guid: voucher.guid, body }, { onSuccess });
    else create.mutate(body, { onSuccess });
  }

  return (
    <>
    <Dialog
      open={open}
      onClose={onClose}
      className="max-w-3xl"
      title={voucher ? `Edit ${voucher.voucher_type} #${voucher.number}` : defaultType ? `New ${defaultType} voucher` : "New voucher"}
      description={voucher ? "Updates this voucher's accounting and inventory lines in Tally." : "Creates a voucher in Tally through the connector."}
    >
      <form noValidate className="max-h-[70vh] space-y-4 overflow-y-auto pr-1" onSubmit={handleSubmit(submit)}>
        {/* ── Header fields ── */}
        <div className="grid gap-3 sm:grid-cols-2">
          <FormField id="v-type" label="Voucher type" error={errors.voucher_type?.message}>
            <select
              id="v-type"
              className="h-9 w-full rounded-md border border-input bg-background px-3 text-sm"
              aria-invalid={!!errors.voucher_type}
              {...register("voucher_type")}
            >
              <option value="">Select type</option>
              {voucher && !VOUCHER_TYPES.some((type) => type.toLowerCase() === voucher.voucher_type.toLowerCase()) ? (
                <option value={voucher.voucher_type}>{voucher.voucher_type}</option>
              ) : null}
              {VOUCHER_TYPES.map((t) => (
                <option key={t} value={t}>{t}</option>
              ))}
            </select>
          </FormField>
          <FormField id="v-date" label="Date" error={errors.date?.message}>
            <Input id="v-date" type="date" aria-invalid={!!errors.date} {...register("date")} />
          </FormField>
        </div>

        <FormField id="v-narration" label="Narration" error={errors.narration?.message}>
          <Input id="v-narration" placeholder="Optional narration" {...register("narration")} />
        </FormField>
        {isPurchaseVoucher ? (
          <>
            <FormField id="v-voucher-number" label="My reference / voucher number" error={errors.voucher_number?.message}>
              <Input
                id="v-voucher-number"
                placeholder={autoNumber ? "Assigned automatically by Tally" : "Enter your voucher number"}
                disabled={Boolean(voucher) || autoNumber}
                value={voucher ? voucher.number : undefined}
                {...(!voucher && !autoNumber ? register("voucher_number") : {})}
              />
            </FormField>
            <FormField id="v-supplier-reference" label="Seller reference / invoice number" error={errors.supplier_reference?.message}>
              <Input id="v-supplier-reference" placeholder="Seller's invoice/reference number" {...register("supplier_reference")} />
            </FormField>
          </>
        ) : (
          <FormField id="v-reference" label="Reference">
            <Input id="v-reference" placeholder="Optional reference" {...register("reference")} />
          </FormField>
        )}

        {!voucher ? (
          <label className="flex items-center gap-2 text-sm">
            <input type="checkbox" {...register("auto_number")} className="rounded border-input" />
            Auto-number in Tally
          </label>
        ) : null}

        {/* ── Line items ── */}
        <div className="space-y-2">
          <div className="flex items-center justify-between">
            <p className="text-sm font-medium">Line items</p>
            <Button type="button" variant="outline" size="sm" onClick={() => append(EMPTY_LINE)}>
              <Plus className="mr-1 size-3" /> Add line
            </Button>
          </div>
          {typeof errors.lines?.message === "string" ? (
            <p className="text-xs text-destructive">{errors.lines.message}</p>
          ) : errors.lines?.root?.message ? (
            <p className="text-xs text-destructive">{errors.lines.root.message}</p>
          ) : null}

          <div className="space-y-2">
            {fields.map((field, index) => (
              <div key={field.id} className="flex items-start gap-2 rounded-md border bg-muted/20 p-2">
                <div className="min-w-0 flex-1 space-y-1">
                  <div className="grid gap-2 sm:grid-cols-3">
                    <div>
                      <Input
                        placeholder="Ledger name"
                        list="v-ledger-list"
                        aria-invalid={!!errors.lines?.[index]?.ledger}
                        {...register(`lines.${index}.ledger`)}
                      />
                      {errors.lines?.[index]?.ledger ? (
                        <p className="mt-0.5 text-xs text-destructive">{errors.lines[index]?.ledger?.message}</p>
                      ) : null}
                      {!voucher ? (
                        <Button
                          type="button"
                          variant="ghost"
                          size="sm"
                          className="mt-1 h-auto px-1 py-0 text-xs"
                          onClick={() => setLedgerCreateTarget(index)}
                        >
                          Create a missing ledger
                        </Button>
                      ) : null}
                    </div>
                    <div>
                      <Input
                        placeholder="Amount"
                        inputMode="decimal"
                        className="num"
                        aria-invalid={!!errors.lines?.[index]?.amount}
                        {...register(`lines.${index}.amount`)}
                      />
                      {errors.lines?.[index]?.amount ? (
                        <p className="mt-0.5 text-xs text-destructive">{errors.lines[index]?.amount?.message}</p>
                      ) : null}
                    </div>
                    <div className="flex items-center gap-2">
                      <select
                        className="h-9 rounded-md border border-input bg-background px-2 text-sm"
                        {...register(`lines.${index}.is_debit`, { setValueAs: (v) => v === "true" || v === true })}
                      >
                        <option value="true">Dr</option>
                        <option value="false">Cr</option>
                      </select>
                      {fields.length > 2 || (fields.length > 1 && hasMappedInventory) ? (
                        <Button type="button" variant="ghost" size="icon" onClick={() => remove(index)} title="Remove line">
                          <Trash2 className="size-3.5 text-muted-foreground" />
                        </Button>
                      ) : null}
                    </div>
                  </div>
                  <BillAllocationFields control={control} register={register} lineIndex={index} />
                </div>
              </div>
            ))}
          </div>

          {/* Balance indicator */}
          <div className={`space-y-1 rounded-md border px-3 py-2 text-xs ${balanced ? "border-green-500/30 bg-green-50 text-green-700 dark:bg-green-900/10 dark:text-green-400" : "border-destructive/30 bg-destructive/5 text-destructive"}`}>
            <div className="flex flex-wrap justify-between gap-2">
              <span>Dr: {drTotal.toFixed(2)}{inventoryDrTotal > 0 ? ` (incl. stock ${inventoryDrTotal.toFixed(2)})` : ""}</span>
              <span>Cr: {crTotal.toFixed(2)}{inventoryCrTotal > 0 ? ` (incl. stock ${inventoryCrTotal.toFixed(2)})` : ""}</span>
              <span>{balanced ? "✓ Balanced" : `Difference: ${Math.abs(drTotal - crTotal).toFixed(2)}`}</span>
            </div>
            {unmappedInventoryTotal > 0 ? (
              <p className="text-amber-700 dark:text-amber-400">
                Stock value {unmappedInventoryTotal.toFixed(2)} is not counted in the balance until an accounting ledger is selected on each stock item.
              </p>
            ) : null}
          </div>
        </div>

        {/* ── Inventory lines ── */}
        <div className="space-y-2">
          <div className="flex items-center justify-between">
            <p className="text-sm font-medium">Inventory lines</p>
            <Button
              type="button"
              variant="outline"
              size="sm"
              onClick={() => {
                const direction = isPurchaseVoucher ? "in" : "out";
                inventoryFields.append({
                  ...EMPTY_INVENTORY_LINE,
                  direction,
                  accounting_ledger: defaultInventoryAccountingLedger(ledgers, direction),
                });
              }}
            >
              <Plus className="mr-1 size-3" /> Add stock item
            </Button>
          </div>
          {inventoryFields.fields.map((field, index) => (
            <div key={field.id} className="space-y-2 rounded-md border bg-muted/20 p-2">
              <div className="grid gap-2 sm:grid-cols-3">
                <select
                  aria-label="Stock item"
                  className="h-9 rounded-md border border-input bg-background px-3 text-sm"
                  {...register(`inventory.${index}.stock_item`, {
                    onChange: (event) => {
                      if (event.target.value === CREATE_STOCK_ITEM_OPTION) {
                        setValue(`inventory.${index}.stock_item`, "", { shouldDirty: true, shouldValidate: true });
                        setCatalogCreateTarget({ endpoint: "stock-items", index });
                        return;
                      }
                      const selectedItem = stockItems.data?.items.find((item) => item.name === event.target.value);
                      if (selectedItem?.unit && !inventory[index]?.unit) {
                        setValue(`inventory.${index}.unit`, selectedItem.unit, { shouldDirty: true, shouldValidate: true });
                      }
                    },
                  })}
                  disabled={stockItems.isPending || stockItems.isError}
                >
                  <option value="">Select a suggested stock item</option>
                  {inventory[index]?.stock_item &&
                    !stockItems.data?.items.some((item) => item.name === inventory[index]?.stock_item) ? (
                      <option value={inventory[index]?.stock_item}>{inventory[index]?.stock_item}</option>
                    ) : null}
                  {(stockItems.data?.items ?? []).map((item) => <option key={item.name} value={item.name}>{item.name}</option>)}
                  {!voucher ? <option value={CREATE_STOCK_ITEM_OPTION}>Create new stock item…</option> : null}
                </select>
                {!voucher && stockItems.isError ? (
                  <Button
                    type="button"
                    variant="ghost"
                    size="sm"
                    className="mt-1 h-auto px-1 py-0 text-xs"
                    onClick={() => setCatalogCreateTarget({ endpoint: "stock-items", index })}
                  >
                    Create a stock item
                  </Button>
                ) : null}
                <div>
                  <Input placeholder="Godown (optional)" list="v-godown-list" {...register(`inventory.${index}.godown`)} />
                  {!voucher ? (
                    <Button type="button" variant="ghost" size="sm" className="mt-1 h-auto px-1 py-0 text-xs" onClick={() => setCatalogCreateTarget({ endpoint: "godowns", index })}>
                      Create a missing godown
                    </Button>
                  ) : null}
                </div>
                <div>
                  {batchCreateIndex === index ? (
                    <>
                      <Input
                        placeholder="New batch number (optional)"
                        {...register(`inventory.${index}.batch_name`)}
                      />
                      <Button type="button" variant="ghost" size="sm" className="mt-1 h-auto px-1 py-0 text-xs" onClick={() => setBatchCreateIndex(null)}>
                        Choose an existing batch
                      </Button>
                    </>
                  ) : (
                    <select
                      aria-label="Batch number"
                      className="h-9 w-full rounded-md border border-input bg-background px-3 text-sm"
                      {...register(`inventory.${index}.batch_name`, {
                        onChange: (event) => {
                          if (event.target.value === CREATE_BATCH_OPTION) {
                            setValue(`inventory.${index}.batch_name`, "", { shouldDirty: true });
                            setBatchCreateIndex(index);
                          }
                        },
                      })}
                    >
                      <option value="">No batch (optional)</option>
                      {inventory[index]?.batch_name &&
                        !batchSuggestions.data?.items.some((item) =>
                          item.stock_item.toLocaleLowerCase() === inventory[index]?.stock_item.toLocaleLowerCase() &&
                          item.batch_name === inventory[index]?.batch_name,
                        ) ? <option value={inventory[index]?.batch_name}>{inventory[index]?.batch_name}</option> : null}
                      {[...new Set((batchSuggestions.data?.items ?? [])
                        .filter((item) => item.stock_item.toLocaleLowerCase() === inventory[index]?.stock_item.toLocaleLowerCase())
                        .map((item) => item.batch_name)
                        .filter(Boolean))].map((batch) => <option key={batch} value={batch}>{batch}</option>)}
                      <option value={CREATE_BATCH_OPTION}>Create new batch number…</option>
                    </select>
                  )}
                  {batchSuggestions.isError ? <p className="mt-1 text-xs text-destructive">Could not load recent batch suggestions.</p> : null}
                </div>
                <select
                  aria-label="Inventory direction"
                  className="h-9 rounded-md border border-input bg-background px-2 text-sm"
                  {...register(`inventory.${index}.direction`)}
                >
                  <option value="out">Out</option>
                  <option value="in">In</option>
                </select>
                <Input
                  placeholder="Quantity"
                  inputMode="decimal"
                  {...register(`inventory.${index}.quantity`, {
                    onChange: (event) => recalculateInventoryAmount(index, "quantity", event.target.value),
                  })}
                />
                <div>
                  <Input placeholder="Unit" list="v-unit-list" {...register(`inventory.${index}.unit`)} />
                  {!voucher ? (
                    <Button type="button" variant="ghost" size="sm" className="mt-1 h-auto px-1 py-0 text-xs" onClick={() => setCatalogCreateTarget({ endpoint: "units", index })}>
                      Create a missing unit
                    </Button>
                  ) : null}
                </div>
                <Input
                  placeholder="Rate"
                  inputMode="decimal"
                  {...register(`inventory.${index}.rate`, {
                    onChange: (event) => recalculateInventoryAmount(index, "rate", event.target.value),
                  })}
                />
                <div>
                  <Input placeholder="Amount (auto)" inputMode="decimal" {...register(`inventory.${index}.amount`)} />
                  <p className="mt-1 text-xs text-muted-foreground">Auto-calculated from quantity × rate</p>
                </div>
                <div className="sm:col-span-3">
                  <Input
                    placeholder="Accounting ledger (optional)"
                    list="v-ledger-list"
                    {...register(`inventory.${index}.accounting_ledger`)}
                  />
                  <p className="mt-1 text-xs text-muted-foreground">
                    Maps this stock value to a ledger and includes it in the voucher balance.
                  </p>
                </div>
                <div className="sm:col-span-2 sm:flex sm:justify-end">
                  <Button type="button" variant="ghost" size="sm" onClick={() => inventoryFields.remove(index)}>
                    <Trash2 className="mr-1 size-3.5 text-muted-foreground" /> Remove stock item
                  </Button>
                </div>
              </div>
            </div>
          ))}
        </div>

        {/* Ledger datalist for autocomplete */}
        <datalist id="v-ledger-list">
          {ledgers.map((l) => (
            <option key={l} value={l} />
          ))}
        </datalist>
        <datalist id="v-godown-list">{(godowns.data?.items ?? []).map((item) => <option key={item.name} value={item.name} />)}</datalist>
        <datalist id="v-unit-list">{(units.data?.items ?? []).map((item) => <option key={item.name} value={item.name} />)}</datalist>
        {stockItems.isError || godowns.isError || units.isError ? (
          <p role="alert" className="text-xs text-destructive">Some inventory suggestions could not be loaded from Tally. You can retry or create the missing master.</p>
        ) : null}

        <FormError error={mutation.error} />
        <div className="flex justify-end gap-2">
          <Button variant="outline" onClick={onClose} disabled={mutation.isPending}>
            Cancel
          </Button>
          <Button type="submit" disabled={mutation.isPending || !balanced}>
            {mutation.isPending ? "Saving to Tally…" : voucher ? "Save changes" : "Create voucher"}
          </Button>
        </div>
      </form>
    </Dialog>
    {!voucher ? (
      <LedgerFormDialog
        companyId={companyId}
        ledger={null}
        open={ledgerCreateTarget !== null}
        groups={ledgerGroups.data?.groups ?? []}
        groupsLoading={ledgerGroups.isPending}
        groupsError={ledgerGroups.error}
        onClose={() => setLedgerCreateTarget(null)}
        onResult={onResult}
        onCreated={(name) => {
          if (ledgerCreateTarget !== null) {
            setValue(`lines.${ledgerCreateTarget}.ledger`, name, { shouldDirty: true, shouldValidate: true });
          }
        }}
      />
    ) : null}
    {!voucher && catalogCreateTarget ? (
      <CatalogMasterDialog
        companyId={companyId}
        endpoint={catalogCreateTarget.endpoint}
        title={catalogCreateTarget.endpoint === "stock-items" ? "Stock item" : catalogCreateTarget.endpoint === "godowns" ? "Godown" : "Unit"}
        master={null}
        open
        onClose={() => setCatalogCreateTarget(null)}
        onResult={onResult}
        onCreated={(name) => {
          setValue(`inventory.${catalogCreateTarget.index}.${catalogCreateTarget.endpoint === "stock-items" ? "stock_item" : catalogCreateTarget.endpoint === "godowns" ? "godown" : "unit"}`, name, { shouldDirty: true, shouldValidate: true });
        }}
      />
    ) : null}
    </>
  );
}
