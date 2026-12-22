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
  infoText: (from: number, to: number, total: number) => string;
  getRowId?: (row: T, index: number) => string;
}

/**
 * Generic server-driven table on top of @tanstack/react-table: header sort
 * toggling (single-column only, matching legacy's first-pair-only
 * behavior), the pager and page-size select, the "Showing x to y of z" info
 * line, the empty/no-match states, and the placeholder-loading state
 * (dimmed rows, `aria-busy`, disabled controls). Takes only props - no
 * fetching, no localStorage, no Devices-specific knowledge - so later
 * stories (Events, Presence, Plugins, Network lists) can reuse it as-is.
 * See the PRD's "Shared <DeviceDataGrid> component".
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
  infoText,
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

  const isEmptyDb = totalCount === 0;
  const isNoMatch = !isEmptyDb && filteredCount === 0;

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
                  return (
                    <th
                      key={header.id}
                      className={canSort ? 'dt-sortable' : undefined}
                      aria-sort={ariaSort}
                      onClick={canSort && !busy ? header.column.getToggleSortingHandler() : undefined}
                    >
                      {header.isPlaceholder ? null : flexRender(header.column.columnDef.header, header.getContext())}
                    </th>
                  );
                })}
              </tr>
            ))}
          </thead>
          <tbody className={isPlaceholderData ? 'dt-dimmed' : undefined}>
            {isEmptyDb || isNoMatch ? (
              <tr>
                <td className="dt-empty" colSpan={columns.length}>
                  {isEmptyDb ? emptyStateText : noMatchText}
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
                aria-label="page size"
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
              aria-label="previous page"
              disabled={busy || pageIndex <= 0}
              onClick={() => onPageIndexChange(pageIndex - 1)}
            >
              {'‹'}
            </button>
            <button
              type="button"
              aria-label="next page"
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
