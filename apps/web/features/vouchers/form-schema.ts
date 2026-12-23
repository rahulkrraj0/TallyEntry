import { z } from "zod";

const AMOUNT = /^\d+(\.\d{1,4})?$/;

const voucherLineSchema = z.object({
  ledger: z.string().trim().min(1, "Select a ledger"),
  amount: z
    .string()
    .trim()
    .min(1, "Enter an amount")
    .refine((v) => AMOUNT.test(v), "Enter a valid positive amount, up to 4 decimals"),
  is_debit: z.boolean(),
  is_party: z.boolean().optional(),
  bill_ref: z.string().trim().optional(),
  bill_allocations: z.array(z.object({
    name: z.string().trim().min(1, "Enter a bill reference"),
    bill_type: z.string().trim().min(1, "Enter a bill type"),
    amount: z.string().trim().min(1, "Enter an allocation amount").refine((v) => AMOUNT.test(v), "Enter a valid amount"),
  })).default([]),
});
const inventoryLineSchema = z.object({
  stock_item: z.string().trim().min(1, "Enter a stock item"),
  godown: z.string().trim().optional(),
  batch_name: z.string().trim().optional(),
  accounting_ledger: z.string().trim().optional(),
  quantity: z.string().trim().min(1, "Enter a quantity").refine((v) => AMOUNT.test(v) && Number(v) > 0, "Enter a valid positive quantity"),
  unit: z.string().trim().optional(),
  rate: z.string().trim().min(1, "Enter a rate").refine((v) => AMOUNT.test(v), "Enter a valid rate"),
  amount: z.string().trim().min(1, "Enter an amount").refine((v) => AMOUNT.test(v) && Number(v) > 0, "Enter a valid positive amount"),
  direction: z.enum(["in", "out"]),
});

export const voucherFormSchema = z
  .object({
    voucher_type: z.string().min(1, "Choose a voucher type"),
    date: z.string().min(1, "Enter a date"),
    reference: z.string().trim().optional(),
    voucher_number: z.string().trim().optional(),
    supplier_reference: z.string().trim().optional(),
    narration: z.string().trim().optional(),
    auto_number: z.boolean(),
    lines: z.array(voucherLineSchema).min(1, "At least one ledger line is required"),
    inventory: z.array(inventoryLineSchema).default([]),
  })
  .refine(
    (v) => v.lines.length + v.inventory.filter((line) => Boolean(line.accounting_ledger?.trim())).length >= 2,
    {
      message: "At least two accounting lines are required (add another ledger line or map a stock item to an accounting ledger)",
      path: ["lines"],
    },
  )
  .refine(
    (v) => {
      let dr = 0;
      let cr = 0;
      for (const line of v.lines) {
        const n = Number(line.amount);
        if (!Number.isFinite(n) || n <= 0) return false;
        if (line.is_debit) dr += n;
        else cr += n;
      }
      for (const line of v.inventory) {
        if (!line.accounting_ledger?.trim()) continue;
        const n = Number(line.amount);
        if (!Number.isFinite(n) || n <= 0) return false;
        if (line.direction === "in") dr += n;
        else cr += n;
      }
      return Math.abs(dr - cr) < 0.0001;
    },
    { message: "Debit total must equal credit total", path: ["lines"] },
  )
  .refine((v) => !v.auto_number || !v.voucher_number, {
    message: "Turn off Tally auto-numbering to enter your own voucher number",
    path: ["voucher_number"],
  });

export type VoucherFormValues = z.infer<typeof voucherFormSchema>;

export function populatedBillAllocations(
  allocations: Array<{ name: string; bill_type: string; amount: string }>,
) {
  return allocations
    .filter((allocation) => allocation.name.trim().length > 0 && Number(allocation.amount) > 0)
    .map((allocation) => ({ ...allocation }));
}

/** Normalize amount: strip leading zeros, trailing fraction zeros. */
function normalizeAmount(value: string): string {
  const v = value.trim() === "" ? "0" : value.trim();
  const [intPart = "0", frac = ""] = v.split(".");
  const i = intPart.replace(/^0+(?=\d)/, "") || "0";
  const f = frac.replace(/0+$/, "");
  return f ? `${i}.${f}` : i;
}

export function createBody(values: VoucherFormValues): Record<string, unknown> {
  const isPurchase = values.voucher_type.toLowerCase().startsWith("purchase");
  const inventory = values.inventory.map((line) => ({
    stock_item: line.stock_item.trim(),
    godown: line.godown?.trim() || "",
    batch_name: line.batch_name?.trim() || "",
    quantity: normalizeAmount(line.quantity),
    unit: line.unit?.trim() || "",
    rate: normalizeAmount(line.rate),
    amount: normalizeAmount(line.amount),
    direction: line.direction,
    ...(line.accounting_ledger?.trim() ? { accounting_ledger: line.accounting_ledger.trim() } : {}),
  }));
  return {
    voucher_type: values.voucher_type,
    date: values.date,
    ...(isPurchase
      ? {
          voucher_number: !values.auto_number ? values.voucher_number?.trim() || undefined : undefined,
          supplier_reference: values.supplier_reference?.trim() || undefined,
        }
      : { reference: values.reference?.trim() || undefined }),
    narration: values.narration?.trim() || undefined,
    auto_number: values.auto_number,
    lines: values.lines.map((line) => ({
      ledger: line.ledger.trim(),
      amount: normalizeAmount(line.amount),
      is_debit: line.is_debit,
      ...(line.is_party !== undefined ? { is_party: line.is_party } : {}),
      ...(line.bill_ref ? { bill_ref: line.bill_ref.trim() } : {}),
      bill_allocations: line.bill_allocations.map((allocation) => ({
        name: allocation.name.trim(),
        bill_type: allocation.bill_type.trim(),
        amount: normalizeAmount(allocation.amount),
      })),
    })),
    inventory,
  };
}

export const VOUCHER_TYPES = [
  "Sales",
  "Purchase",
  "Payment",
  "Receipt",
  "Contra",
  "Journal",
  "Credit Note",
  "Debit Note",
] as const;
