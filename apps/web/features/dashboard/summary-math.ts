/**
 * Exact decimal arithmetic helpers for dashboard summary cards.
 * Uses BigInt rather than IEEE-754 numbers so accounting totals are never rounded.
 */

export type BalanceSide = "Dr" | "Cr" | "";

export interface BalanceValue {
  amount: string;
  side: BalanceSide;
}

export interface BookSummaryInput {
  closing: BalanceValue;
  tally_closing: BalanceValue | null;
  reconciles: boolean | null;
}

interface ParsedDecimal {
  negative: boolean;
  intPart: string;
  fracPart: string;
}

const DECIMAL_PATTERN = /^([-+]?)(\d+)(?:\.(\d+))?$/;

function parseDecimal(raw: string): ParsedDecimal | null {
  const match = DECIMAL_PATTERN.exec(raw.trim());
  if (!match) return null;
  const [, sign = "", intPart = "0", fracPart = ""] = match;
  return {
    negative: sign === "-",
    intPart: intPart.replace(/^0+(?=\d)/, ""),
    fracPart,
  };
}

function toScaledBigInt(parsed: ParsedDecimal, scale: number): bigint {
  const padded = parsed.fracPart.padEnd(scale, "0");
  const magnitude = BigInt(`${parsed.intPart}${padded}`);
  return parsed.negative ? -magnitude : magnitude;
}

function formatScaledBigInt(value: bigint, scale: number): string {
  const negative = value < 0n;
  const abs = negative ? -value : value;
  if (scale === 0) return `${negative ? "-" : ""}${abs.toString()}`;

  const raw = abs.toString().padStart(scale + 1, "0");
  const intPart = raw.slice(0, raw.length - scale);
  let fracPart = raw.slice(raw.length - scale).replace(/0+$/, "");
  if (fracPart.length < 2) fracPart = fracPart.padEnd(2, "0");
  return `${negative ? "-" : ""}${intPart}.${fracPart}`;
}

/**
 * Sum Cash or Bank closing balances on the asset (debit-positive) convention:
 * Dr increases the balance, Cr reduces it (e.g. bank overdraft).
 * Returns the exact unsigned decimal string and explicit Dr/Cr side.
 */
export function sumAssetBalances(balances: BalanceValue[]): BalanceValue {
  if (balances.length === 0) return { amount: "0.00", side: "" };

  const entries: Array<{ parsed: ParsedDecimal; side: BalanceSide }> = [];
  let maxScale = 2;

  for (const balance of balances) {
    const parsed = parseDecimal(balance.amount);
    if (!parsed) continue;
    if (parsed.fracPart.length > maxScale) maxScale = parsed.fracPart.length;
    entries.push({ parsed, side: balance.side });
  }

  let netDebit = 0n;
  for (const { parsed, side } of entries) {
    const mag = toScaledBigInt(parsed, maxScale);
    const absMag = mag < 0n ? -mag : mag;
    if (side === "Dr") netDebit += absMag;
    else if (side === "Cr") netDebit -= absMag;
    else netDebit += mag;
  }

  if (netDebit > 0n) {
    return { amount: formatScaledBigInt(netDebit, maxScale), side: "Dr" };
  }
  if (netDebit < 0n) {
    return { amount: formatScaledBigInt(-netDebit, maxScale), side: "Cr" };
  }
  return { amount: "0.00", side: "" };
}

/** Pick Tally's authoritative closing balance when present; otherwise fall back to the computed closing. */
export function summarizeBooks(books: BookSummaryInput[]): {
  total: BalanceValue;
  ledgerCount: number;
  hasMismatch: boolean;
} {
  const balances = books.map((book) => book.tally_closing ?? book.closing);
  return {
    total: sumAssetBalances(balances),
    ledgerCount: books.length,
    hasMismatch: books.some((book) => book.reconciles === false),
  };
}

/** True if a decimal string represents a strictly positive value. */
export function isPositiveDecimal(raw: string | null | undefined): boolean {
  if (!raw) return false;
  const parsed = parseDecimal(raw);
  if (!parsed) return false;
  return toScaledBigInt(parsed, parsed.fracPart.length) > 0n;
}
