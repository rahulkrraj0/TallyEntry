import { format, formatDistanceToNowStrict, isValid, parseISO } from "date-fns";

function toDate(value: string | null | undefined): Date | null {
  if (!value) return null;
  const date = parseISO(value);
  return isValid(date) ? date : null;
}

export function formatDate(value: string | null | undefined): string {
  const date = toDate(value);
  return date ? format(date, "dd MMM yyyy") : "—";
}

export function formatDateTime(value: string | null | undefined): string {
  const date = toDate(value);
  return date ? format(date, "dd MMM yyyy, HH:mm") : "—";
}

export function formatRelative(value: string | null | undefined): string {
  const date = toDate(value);
  return date ? `${formatDistanceToNowStrict(date)} ago` : "never";
}

/** Financial year label such as "FY 2026-27" from start/end ISO dates. */
export function formatFinancialYear(start: string | null | undefined, end: string | null | undefined): string {
  const s = toDate(start);
  const e = toDate(end);
  if (!s || !e) return "—";
  return `FY ${format(s, "yyyy")}-${format(e, "yy")}`;
}

export { formatAmount } from "./amount";
