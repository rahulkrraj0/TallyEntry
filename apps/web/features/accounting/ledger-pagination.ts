export const LEDGER_PAGE_SIZE = 30;

export function paginateLatestRows<T>(rows: T[], page: number) {
  const pageCount = Math.max(1, Math.ceil(rows.length / LEDGER_PAGE_SIZE));
  const currentPage = Math.min(page, pageCount - 1);
  const end = rows.length - currentPage * LEDGER_PAGE_SIZE;
  const start = Math.max(0, end - LEDGER_PAGE_SIZE);

  return {
    rows: rows.slice(start, end),
    start,
    end,
    page: currentPage,
    hasOlder: start > 0,
    hasNewer: currentPage > 0,
  };
}
