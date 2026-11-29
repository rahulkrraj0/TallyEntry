import { z } from "zod";

import type { Ledger } from "./normalize";

const AMOUNT = /^-?\d+(\.\d{1,4})?$/;

export const ledgerFormSchema = z.object({
  name: z.string().trim().min(1, "Enter a ledger name").max(255),
  parent_group: z.string().trim().min(1, "Enter the group this ledger sits under"),
  // Empty means 0. Kept as a decimal string end to end so no amount is ever rounded by a float.
  opening_balance: z
    .string()
    .trim()
    .refine((v) => v === "" || AMOUNT.test(v), "Enter a valid amount, up to 4 decimals"),
});
export type LedgerFormValues = z.infer<typeof ledgerFormSchema>;

/** Strip sign noise and zeros so "10", "10.00" and "+010.0" compare equal. */
export function normalizeAmount(value: string): string {
  const v = value.trim() === "" ? "0" : value.trim();
  const negative = v.startsWith("-");
  const [intPart = "0", frac = ""] = v.replace(/^[-+]/, "").split(".");
  const i = intPart.replace(/^0+(?=\d)/, "") || "0";
  const f = frac.replace(/0+$/, "");
  const out = f ? `${i}.${f}` : i;
  return negative && out !== "0" ? `-${out}` : out;
}

export function createBody(values: LedgerFormValues): Record<string, string> {
  const body: Record<string, string> = {
    name: values.name.trim(),
    parent_group: values.parent_group.trim(),
    opening_balance: normalizeAmount(values.opening_balance),
  };
  return body;
}

/** PATCH body with only what changed (the API rejects an empty body). */
export function updateBody(original: Ledger, values: LedgerFormValues): Record<string, string> {
  const body: Record<string, string> = {};
  if (values.name.trim() !== original.name) body.name = values.name.trim();
  if (values.parent_group.trim() !== original.parentGroup) body.parent_group = values.parent_group.trim();
  if (normalizeAmount(values.opening_balance) !== normalizeAmount(original.openingBalance)) {
    body.opening_balance = normalizeAmount(values.opening_balance);
  }
  return body;
}
