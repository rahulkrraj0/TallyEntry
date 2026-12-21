export const DEFAULT_PAGE_SIZE = 50;

export type PageToken = number | "ellipsis";

/**
 * Returns 1-indexed page buttons to display, using "ellipsis" when totalPages is large.
 * Always includes page 1, the last page, and the current page with its immediate neighbors.
 */
export function getPageNumbers(currentPage: number, totalPages: number): PageToken[] {
  const count = Math.max(1, Math.floor(totalPages));
  const current = Math.min(Math.max(1, Math.floor(currentPage)), count);
  if (count <= 7) {
    return Array.from({ length: count }, (_, index) => index + 1);
  }

  const pages = new Set<number>([1, count, current - 1, current, current + 1]);
  if (current <= 3) {
    pages.add(2);
    pages.add(3);
    pages.add(4);
  }
  if (current >= count - 2) {
    pages.add(count - 1);
    pages.add(count - 2);
    pages.add(count - 3);
  }

  const sorted = [...pages].filter((page) => page >= 1 && page <= count).sort((a, b) => a - b);
  const tokens: PageToken[] = [];
  for (let i = 0; i < sorted.length; i += 1) {
    const page = sorted[i]!;
    const prev = sorted[i - 1];
    if (prev !== undefined && page - prev > 1) {
      tokens.push("ellipsis");
    }
    tokens.push(page);
  }
  return tokens;
}

/** Client-side slice helper enforcing a clamped 1-indexed page and max page size. */
export function paginateRows<T>(rows: T[], page: number, pageSize = DEFAULT_PAGE_SIZE) {
  const size = Math.max(1, Math.min(DEFAULT_PAGE_SIZE, Math.floor(pageSize)));
  const total = rows.length;
  const totalPages = Math.max(1, Math.ceil(total / size));
  const currentPage = Math.min(Math.max(1, Math.floor(page)), totalPages);
  const start = (currentPage - 1) * size;
  return {
    rows: rows.slice(start, start + size),
    page: currentPage,
    pageSize: size,
    total,
    totalPages,
    start,
    end: Math.min(start + size, total),
  };
}
