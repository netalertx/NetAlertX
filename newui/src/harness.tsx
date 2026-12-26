import { StrictMode, useState } from 'react';
import { createRoot } from 'react-dom/client';
import type { ColumnDef, SortingState } from '@tanstack/react-table';
import { DeviceDataGrid } from './components/DeviceDataGrid';

// PRD Test 20: proves <DeviceDataGrid> is reusable with a trivial non-Devices
// column set and fake rows, no localStorage access and no Devices-specific
// code anywhere in this file. Exposes window.__harness for the Playwright
// test to inject a fetch delay (placeholder-state assertions) without this
// file importing anything from the Devices page.
interface Widget {
  id: number;
  label: string;
}

const ALL_ROWS: Widget[] = Array.from({ length: 7 }, (_, i) => ({ id: i + 1, label: `Widget ${i + 1}` }));

const columns: ColumnDef<Widget, unknown>[] = [
  { id: 'id', accessorKey: 'id', header: 'ID' },
  { id: 'label', accessorKey: 'label', header: 'Label' },
];

function Harness() {
  const [sorting, setSorting] = useState<SortingState>([]);
  const [pageIndex, setPageIndex] = useState(0);
  const [pageSize, setPageSize] = useState(3);
  const [loading, setLoading] = useState(false);

  const sorted = sorting[0]
    ? [...ALL_ROWS].sort((a, b) => {
      const dir = sorting[0].desc ? -1 : 1;
      const field = sorting[0].id as keyof Widget;
      if (a[field] > b[field]) return dir;
      if (a[field] < b[field]) return -dir;
      return 0;
    })
    : ALL_ROWS;
  const page = sorted.slice(pageIndex * pageSize, pageIndex * pageSize + pageSize);

  // Exposed so a Playwright test can flip this on to exercise the
  // placeholder-loading state (dimmed rows, aria-busy, disabled controls)
  // with no fetch/network involved.
  (window as unknown as { __harnessSetLoading: (v: boolean) => void }).__harnessSetLoading = setLoading;

  return (
    <DeviceDataGrid
      columns={columns}
      data={page}
      totalCount={ALL_ROWS.length}
      filteredCount={ALL_ROWS.length}
      sorting={sorting}
      onSortingChange={setSorting}
      pageIndex={pageIndex}
      pageSize={pageSize}
      pageSizeOptions={[3, 5, 7]}
      onPageIndexChange={setPageIndex}
      onPageSizeChange={(size) => { setPageSize(size); setPageIndex(0); }}
      isLoading={false}
      isPlaceholderData={loading}
      emptyStateText="No widgets"
      noMatchText="No matching widgets"
      loadingText="Loading widgets"
      pageSizeLabel="page size"
      prevPageLabel="previous page"
      nextPageLabel="next page"
      infoText={(from, to, total) => `Showing ${from} to ${to} of ${total}`}
      getRowId={(row) => String(row.id)}
    />
  );
}

const rootEl = document.getElementById('root');
if (!rootEl) {
  throw new Error('#root element not found');
}

createRoot(rootEl).render(
  <StrictMode>
    <Harness />
  </StrictMode>,
);
