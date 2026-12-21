"use client";

import { Button } from "@/components/ui/button";

import { DEFAULT_PAGE_SIZE, getPageNumbers } from "./pagination-math";

export { DEFAULT_PAGE_SIZE, getPageNumbers, paginateRows } from "./pagination-math";

interface PaginationProps {
  /** 1-indexed current page. */
  page: number;
  pageSize?: number;
  /** Number of items rendered on the current page. */
  itemCount: number;
  /** Total item count when known from the server or client array. */
  totalItems?: number;
  /** Used when totalItems is unknown (cursor/offset feeds without a total). */
  hasMore?: boolean;
  loading?: boolean;
  noun?: string;
  onPageChange: (page: number) => void;
}

export function Pagination({
  page,
  pageSize = DEFAULT_PAGE_SIZE,
  itemCount,
  totalItems,
  hasMore,
  loading = false,
  noun,
  onPageChange,
}: PaginationProps) {
  const safePage = Math.max(1, page);
  const knownTotal = typeof totalItems === "number";
  const totalPages = knownTotal
    ? Math.max(1, Math.ceil(totalItems / pageSize))
    : Math.max(safePage + (hasMore ? 1 : 0), 1);
  const canPrev = safePage > 1 && !loading;
  const canNext = knownTotal ? safePage < totalPages && !loading : Boolean(hasMore) && !loading;

  const start = itemCount === 0 ? 0 : (safePage - 1) * pageSize + 1;
  const end = itemCount === 0 ? 0 : knownTotal ? Math.min((safePage - 1) * pageSize + itemCount, totalItems) : (safePage - 1) * pageSize + itemCount;

  const summary = knownTotal
    ? totalItems === 0
      ? `0${noun ? ` ${noun}` : ""}`
      : `${start}–${end} of ${totalItems}${noun ? ` ${noun}` : ""}`
    : itemCount === 0
      ? `0${noun ? ` ${noun}` : ""}`
      : `Showing ${start}–${end}${noun ? ` ${noun}` : ""}`;

  const tokens = getPageNumbers(safePage, totalPages);

  return (
    <nav aria-label="Pagination" className="no-print flex flex-wrap items-center justify-between gap-3 text-sm text-muted-foreground">
      <span className="text-xs sm:text-sm">
        {summary}
        {totalPages > 1 ? ` · Page ${safePage}${knownTotal ? ` of ${totalPages}` : ""}` : ""}
      </span>
      <div className="flex flex-wrap items-center gap-1.5">
        <Button
          type="button"
          variant="outline"
          size="sm"
          disabled={!canPrev}
          onClick={() => onPageChange(safePage - 1)}
        >
          Previous
        </Button>
        {tokens.map((token, index) =>
          token === "ellipsis" ? (
            <span key={`ellipsis-${index}`} className="px-1.5 text-xs text-muted-foreground" aria-hidden>
              …
            </span>
          ) : (
            <Button
              key={token}
              type="button"
              variant={token === safePage ? "default" : "outline"}
              size="sm"
              className="min-w-8 px-2.5"
              disabled={loading || token === safePage}
              aria-current={token === safePage ? "page" : undefined}
              aria-label={`Page ${token}`}
              onClick={() => onPageChange(token)}
            >
              {token}
            </Button>
          ),
        )}
        <Button
          type="button"
          variant="outline"
          size="sm"
          disabled={!canNext}
          onClick={() => onPageChange(safePage + 1)}
        >
          Next
        </Button>
      </div>
    </nav>
  );
}
