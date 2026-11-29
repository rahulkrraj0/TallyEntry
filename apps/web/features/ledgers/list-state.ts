import type { Ledger } from "./normalize";

export type SortKey = "name-asc" | "name-desc" | "balance-asc" | "balance-desc";
export const PAGE_SIZE = 25;

export interface ListQuery {
  search: string;
  group: string;
  sort: SortKey;
  page: number;
}

/** Sorting only: display always uses the exact string, never this number. */
function balanceOf(l: Ledger): number {
  const n = Number(l.openingBalance);
  return Number.isFinite(n) ? n : 0;
}

export function groupsOf(ledgers: Ledger[]): string[] {
  return [...new Set(ledgers.map((l) => l.parentGroup).filter(Boolean))].sort((a, b) => a.localeCompare(b));
}

export function filterSortPage(ledgers: Ledger[], q: ListQuery) {
  const needle = q.search.trim().toLowerCase();
  let rows = ledgers.filter(
    (l) =>
      (!q.group || l.parentGroup === q.group) &&
      (!needle || l.name.toLowerCase().includes(needle) || l.parentGroup.toLowerCase().includes(needle)),
  );
  const dir = q.sort.endsWith("desc") ? -1 : 1;
  rows = [...rows].sort((a, b) =>
    q.sort.startsWith("name") ? dir * a.name.localeCompare(b.name) : dir * (balanceOf(a) - balanceOf(b)) || a.name.localeCompare(b.name),
  );
  const pageCount = Math.max(1, Math.ceil(rows.length / PAGE_SIZE));
  const page = Math.min(Math.max(1, q.page), pageCount);
  return { total: rows.length, page, pageCount, rows: rows.slice((page - 1) * PAGE_SIZE, page * PAGE_SIZE) };
}
