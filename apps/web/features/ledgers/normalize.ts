/**
 * The API passes the connector's ledger payload through untouched, so its exact shape is defined by the
 * .NET connector, not by the API. This module accepts the shapes that are plausible (a bare array, or an
 * object holding the array under `ledgers` / `items` / `data`) and the common field spellings.
 * Anything it cannot recognise is reported as an error instead of being guessed at.
 * Tighten this once the connector's real response is confirmed (see docs/BACKEND_CONTRACT.md).
 */

export interface Ledger {
  /** Identifier used in /ledgers/{id}: tally_id, id, guid, or the ledger name as a last resort. */
  id: string;
  name: string;
  parentGroup: string;
  /** Decimal string, never a float. */
  openingBalance: string;
}

export interface NormalizedLedgers {
  ledgers: Ledger[];
  /** Items that had no usable name. */
  skipped: number;
}

type UnknownRecord = Record<string, unknown>;

function isRecord(v: unknown): v is UnknownRecord {
  return typeof v === "object" && v !== null && !Array.isArray(v);
}

function firstText(obj: UnknownRecord, keys: string[]): string | null {
  for (const key of keys) {
    const v = obj[key];
    if (typeof v === "string" && v.trim() !== "") return v;
    if (typeof v === "number" && Number.isFinite(v)) return String(v);
  }
  return null;
}

export function extractList(payload: unknown): unknown[] | null {
  if (Array.isArray(payload)) return payload;
  if (isRecord(payload)) {
    for (const key of ["ledgers", "items", "data", "results"]) {
      const v = payload[key];
      if (Array.isArray(v)) return v;
    }
  }
  return null;
}

export function normalizeLedgers(payload: unknown): NormalizedLedgers | null {
  const list = extractList(payload);
  if (!list) return null;

  const ledgers: Ledger[] = [];
  let skipped = 0;
  for (const item of list) {
    if (!isRecord(item)) {
      skipped += 1;
      continue;
    }
    const name = firstText(item, ["name", "ledger_name", "Name"]);
    if (!name) {
      skipped += 1;
      continue;
    }
    ledgers.push({
      id: firstText(item, ["tally_id", "id", "guid", "ledger_id"]) ?? name,
      name,
      parentGroup: firstText(item, ["parent_group", "parent", "group", "under"]) ?? "",
      openingBalance: firstText(item, ["opening_balance", "openingBalance"]) ?? "0",
    });
  }
  return { ledgers, skipped };
}

/** Shape of an unrecognised payload, for the error message (keys only, never values). */
export function describeShape(payload: unknown): string {
  if (Array.isArray(payload)) return "an array";
  if (isRecord(payload)) return `an object with keys: ${Object.keys(payload).slice(0, 8).join(", ") || "(none)"}`;
  return typeof payload;
}
