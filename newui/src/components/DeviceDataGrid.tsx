import type { ReactNode } from 'react';
import {
  type ColumnDef,
  type SortingState,
  flexRender,
  getCoreRowModel,
  useReactTable,
} from '@tanstack/react-table';
import './DeviceDataGrid.css';

export interface DeviceDataGridProps<T> {
  columns: ColumnDef<T, unknown>[];
  data: T[];
  /** Raw DB count, before search/filters - used for the empty-table state. */
  totalCount: number;
  /** Count after search/filters - used for the no-match state and the info line. */
  filteredCount: number;
  sorting: SortingState;
  onSortingChange: (next: SortingState) => void;
  pageIndex: number;
  pageSize: number;
  pageSizeOptions: number[];
  onPageIndexChange: (pageIndex: number) => void;
  onPageSizeChange: (pageSize: number) => void;
  isLoading: boolean;
  isPlaceholderData: boolean;
  emptyStateText: ReactNode;
  noMatchText: string;
  /** Shown instead of emptyStateText/noMatchText during the very first fetch (isLoading, no data yet) - without this, totalCount/filteredCount default to 0 before the first response arrives, making an instance with real devices flash "no devices found" every load. */
  loadingText: ReactNode;
  /** True while the caller's query is in a failed state with nothing to show for the current key - suppresses emptyStateText/noMatchText (an error is not the same claim as "the database/search genuinely has zero rows") and renders a blank body instead, leaving the caller's own error message/retry action as the only indicator. */
  hasError?: boolean;
  infoText: (from: number, to: number, total: number) => string;
  /** Accessible names for the page-size select and pager buttons - callers localize these through useStrings() rather than this generic, Devices-agnostic component hardcoding English. */
  pageSizeLabel: string;
  prevPageLabel: string;
  nextPageLabel: string;
  getRowId?: (row: T, index: number) => string;
}

/**
 * Generic server-driven table on top of @tanstack/react-table: header sort
 * toggling (single-column only, matching legacy's first-pair-only
 * behavior), the pager and page-size select, the "Showing x to y of z" info
 * line, the empty/no-match/error states, and the placeholder-loading state
 * (dimmed rows, `aria-busy`, disabled controls). Takes only props - no
 * fetching, no localStorage, no Devices-specific knowledge - so later
 * pages (Events, Presence, Plugins, Network lists) can reuse it as-is.
 */
export function DeviceDataGrid<T>({
  columns,
  data,
  totalCount,
  filteredCount,
  sorting,
  onSortingChange,
  pageIndex,
  pageSize,
  pageSizeOptions,
  onPageIndexChange,
  onPageSizeChange,
  isLoading,
  isPlaceholderData,
  emptyStateText,
  noMatchText,
  loadingText,
  hasError = false,
  infoText,
  pageSizeLabel,
  prevPageLabel,
  nextPageLabel,
  getRowId,
}: DeviceDataGridProps<T>) {
  const table = useReactTable({
    data,
    columns,
    state: { sorting },
    manualSorting: true,
    manualPagination: true,
    enableMultiSort: false,
    enableSortingRemoval: false,
    onSortingChange: (updater) => {
      const next = typeof updater === 'function' ? updater(sorting) : updater;
      // Legacy only ever sends the first sort pair - keep state itself
      // single-entry too, so a caller reading `sorting` never sees a second
      // pair accumulate.
      onSortingChange(next.length > 0 ? [next[next.length - 1]] : []);
    },
    getCoreRowModel: getCoreRowModel(),
    getRowId,
  });

  const pageCount = Math.max(1, Math.ceil(filteredCount / pageSize));
  const from = filteredCount === 0 ? 0 : pageIndex * pageSize + 1;
  const to = Math.min(filteredCount, (pageIndex + 1) * pageSize);
  const busy = isLoading || isPlaceholderData;

  // The very first fetch (isLoading, no rows yet) leaves totalCount/
  // filteredCount at their caller-side defaults of 0 - without this check,
  // that reads as "database is empty" (or "no results match") every time,
  // even on an instance with real devices, until the first response lands.
  // `hasError` suppresses both the same way: a failed request saying
  // nothing about whether the database/search actually has zero rows is a
  // different claim than genuinely confirming zero rows, and the caller
  // already surfaces its own error message/retry action elsewhere - this
  // just leaves the body blank instead of double-reporting "empty" for a
  // query that never actually answered that question.
  const isInitialLoad = !hasError && isLoading && data.length === 0;
  const isEmptyDb = !isInitialLoad && !hasError && totalCount === 0;
  const isNoMatch = !isInitialLoad && !isEmptyDb && !hasError && filteredCount === 0;

  return (
    <div className="dt-root">
      <div className="dt-scroll">
        <table className="dt-table" aria-busy={busy}>
          <thead className="dt-thead">
            {table.getHeaderGroups().map((headerGroup) => (
              <tr key={headerGroup.id}>
                {headerGroup.headers.map((header) => {
                  const canSort = header.column.getCanSort();
                  const sortDir = header.column.getIsSorted();
                  let ariaSort: 'ascending' | 'descending' | undefined;
                  if (sortDir === 'asc') {
                    ariaSort = 'ascending';
                  } else if (sortDir === 'desc') {
                    ariaSort = 'descending';
                  }
                  const sortHandler = canSort && !busy ? header.column.getToggleSortingHandler() : undefined;
                  return (
                    <th
                      key={header.id}
                      className={canSort ? 'dt-sortable' : undefined}
                      aria-sort={ariaSort}
                      role={sortHandler ? 'button' : undefined}
                      tabIndex={sortHandler ? 0 : undefined}
                      onClick={sortHandler}
                      onKeyDown={sortHandler ? (e) => {
                        // Mirrors a native <button>'s activation keys - a
                        // sortable header with only onClick is mouse-only,
                        // unreachable from the keyboard entirely.
                        if (e.key === 'Enter' || e.key === ' ') {
                          e.preventDefault();
                          sortHandler(e);
                        }
                      } : undefined}
                    >
                      {header.isPlaceholder ? null : flexRender(header.column.columnDef.header, header.getContext())}
                    </th>
                  );
                })}
              </tr>
            ))}
          </thead>
          <tbody className={isPlaceholderData ? 'dt-dimmed' : undefined}>
            {isInitialLoad || isEmptyDb || isNoMatch ? (
              <tr>
                <td className="dt-empty" colSpan={columns.length}>
                  {isInitialLoad ? loadingText : isEmptyDb ? emptyStateText : noMatchText}
                </td>
              </tr>
            ) : (
              table.getRowModel().rows.map((row) => (
                <tr key={row.id}>
                  {row.getVisibleCells().map((cell) => (
                    <td key={cell.id}>{flexRender(cell.column.columnDef.cell, cell.getContext())}</td>
                  ))}
                </tr>
              ))
            )}
          </tbody>
        </table>
        <div className="dt-footer">
          <div className="dt-info">{infoText(from, to, filteredCount)}</div>
          <div className="dt-controls">
            <label className="dt-page-size">
              <select
                aria-label={pageSizeLabel}
                data-dt-control="page-size"
                value={pageSize}
                disabled={busy}
                onChange={(e) => onPageSizeChange(parseInt(e.target.value, 10))}
              >
                {pageSizeOptions.map((opt) => (
                  <option key={opt} value={opt}>{opt}</option>
                ))}
              </select>
            </label>
            <button
              type="button"
              aria-label={prevPageLabel}
              data-dt-control="prev-page"
              disabled={busy || pageIndex <= 0}
              onClick={() => onPageIndexChange(pageIndex - 1)}
            >
              {'‹'}
            </button>
            <button
              type="button"
              aria-label={nextPageLabel}
              data-dt-control="next-page"
              disabled={busy || pageIndex >= pageCount - 1}
              onClick={() => onPageIndexChange(pageIndex + 1)}
            >
              {'›'}
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}
