import { useEffect, useMemo, useRef, useState } from 'react';
import type { ColumnDef, SortingState } from '@tanstack/react-table';
import { DeviceDataGrid } from '../../components/DeviceDataGrid';
import { useAuthToken } from '../../hooks/useAuthToken';
import { useSettings } from '../../hooks/useSettings';
import { useStrings } from '../../hooks/useStrings';
import { AuthError, useDevices, type DeviceRow } from '../../hooks/useDevices';
import {
  computeTableColumnOrder,
  computeVisibleColumnOrder,
  DEVICE_COLUMN_FIELDS,
  fieldAtPosition,
} from './columns';
import {
  getPageSize,
  getSortOrder,
  setPageSize as persistPageSize,
  setSortOrder as persistSortOrder,
  setVisibleMacs,
} from '../../shared/preferences';
import { parseUrlAnchor, getPageSizeMenuValues } from '../../shared/common';
import {
  ChildrenCountCell,
  FavoriteCell,
  LastIpCell,
  MacCell,
  NameCell,
  RandomMacCell,
  RawCell,
  StatusCell,
  TimestampCell,
} from './cells';

/**
 * Position of `field` in the full (hidden-included) column order - the
 * inverse of fieldAtPosition, used to persist nax_parTableOrder on a header click.
 * @param field - the GraphQL field name to locate.
 * @param selectedKeys - the setting's selected column label keys, in order.
 * @param availableKeys - the full available-columns order (UI_device_columns' setOptions).
 * @returns the field's position in the full column order, or -1 if not found.
 */
function positionOfField(field: string, selectedKeys: string[], availableKeys: string[]): number {
  const order = computeTableColumnOrder(selectedKeys, availableKeys);
  const fieldIndex = DEVICE_COLUMN_FIELDS.indexOf(field);
  return order.indexOf(fieldIndex);
}

/**
 * The spike's Devices page: wires useAuthToken/useSettings/useStrings/
 * useDevices and the shared preferences module into <DeviceDataGrid>. See the
 * PRD's "Design" section in full - this file is the one place all of that
 * comes together; everything it depends on is its own module instead of
 * being inlined here, so <DeviceDataGrid> stays Devices-agnostic.
 */
export function DevicesPage() {
  const authQuery = useAuthToken();
  const [authFailed, setAuthFailed] = useState(false);
  const token = authFailed ? undefined : authQuery.data?.apiToken;

  const settingsQuery = useSettings();
  const stringsQuery = useStrings(settingsQuery.data?.uiLang);

  // Status from the URL hash, parsed once like legacy's getUrlAnchor() -
  // see the PRD's "Preferences: Status".
  const status = useMemo(() => parseUrlAnchor(window.location.hash, 'my_devices'), []);

  const selectedColumns = settingsQuery.data?.selectedColumns ?? [];
  const availableColumns = settingsQuery.data?.availableColumns ?? [];
  const fullColumnCount = availableColumns.length || selectedColumns.length;
  const visibleOrder = useMemo(
    () => computeVisibleColumnOrder(selectedColumns, availableColumns),
    [selectedColumns, availableColumns],
  );
  // UI_DEFAULT_PAGE_SIZE is a freeform integer setting (no enum), so it
  // must be selectable even when it isn't one of the 7 base menu values -
  // matches legacy's getLengthMenu(newEntry) (ui_components.js:1191).
  const pageSizeOptions = useMemo(
    () => getPageSizeMenuValues(settingsQuery.data?.defaultPageSize ?? 10),
    [settingsQuery.data?.defaultPageSize],
  );

  const [pageIndex, setPageIndex] = useState(0);
  const [pageSize, setPageSizeState] = useState<number | null>(null);
  const [sorting, setSorting] = useState<SortingState | null>(null);
  const [search, setSearch] = useState('');
  const [debouncedSearch, setDebouncedSearch] = useState('');

  // Read stored preferences once settings have resolved (need
  // defaultPageSize/fullColumnCount first) - see "Preferences: Page size /
  // Sort" ("the stored value wins; UI_DEFAULT_PAGE_SIZE is only the
  // fallback").
  useEffect(() => {
    if (!settingsQuery.data || pageSize !== null) return;
    setPageSizeState(getPageSize(window.localStorage, settingsQuery.data.defaultPageSize));
  }, [settingsQuery.data, pageSize]);

  useEffect(() => {
    if (fullColumnCount === 0 || sorting !== null) return;
    const [index, dir] = getSortOrder(window.localStorage, fullColumnCount);
    const field = fieldAtPosition(index, selectedColumns, availableColumns);
    const isVisible = field !== undefined && visibleOrder.some((i) => DEVICE_COLUMN_FIELDS[i] === field);
    setSorting(isVisible ? [{ id: field, desc: dir === 'desc' }] : []);
    // Keep the raw index/dir for the GraphQL request even if the field
    // isn't currently a visible column (ported quirk - see preferences.ts).
    sortPositionRef.current = { index, dir };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [fullColumnCount]);

  // Debounced search, 750ms idle, server-side (ported from
  // devices-table.js:601-611).
  useEffect(() => {
    const id = setTimeout(() => setDebouncedSearch(search), 750);
    return () => clearTimeout(id);
  }, [search]);

  const sortPositionRef = useRef<{ index: number; dir: 'asc' | 'desc' }>({ index: 3, dir: 'desc' });

  // Deliberately independent of `sorting` (the TanStack visual state, which
  // is [] when the stored position lands on a hidden column - see the
  // ported quirk in preferences.ts/columns.ts): the GraphQL request must
  // still carry that hidden column's field, exactly like legacy's
  // mapColumnIndexToFieldName does regardless of visibility.
  const sortField = availableColumns.length > 0
    ? fieldAtPosition(sortPositionRef.current.index, selectedColumns, availableColumns)
    : undefined;

  const devicesOptions = useMemo(() => {
    const order: 'ASC' | 'DESC' = sortPositionRef.current.dir === 'desc' ? 'DESC' : 'ASC';
    const sort = sortField ? [{ field: sortField, order }] : [];
    return {
      page: pageIndex + 1,
      limit: pageSize ?? settingsQuery.data?.defaultPageSize ?? 10,
      sort,
      search: debouncedSearch,
      status,
      filters: [] as unknown[],
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [pageIndex, pageSize, sortField, sortPositionRef.current.dir, debouncedSearch, status, settingsQuery.data?.defaultPageSize]);

  // Gate on settings too, not just the token: until columns/page-size are
  // known, devicesOptions would use placeholder values (sort: [], the
  // fallback page size) - enabling the query before then would fire one
  // throwaway request with the wrong sort, immediately superseded by a
  // second, correctly-sorted one once settings arrive.
  const devicesQuery = useDevices(settingsQuery.data ? token : undefined, devicesOptions);

  useEffect(() => {
    if (devicesQuery.error instanceof AuthError) {
      setAuthFailed(true);
    }
  }, [devicesQuery.error]);

  // RTL: set dir/lang on the root element once the locale resolves (epic
  // decision 12) - legacy never does this, so there is no prior value to
  // preserve.
  useEffect(() => {
    if (!stringsQuery.data) return;
    document.documentElement.lang = stringsQuery.data.langCode;
    document.documentElement.dir = stringsQuery.data.isRtl ? 'rtl' : 'ltr';
  }, [stringsQuery.data]);

  // ntx_visible_macs: written on beforeunload as the comma-joined MACs of
  // the currently shown rows, in display order (PRD "Preferences").
  const rowsRef = useRef<DeviceRow[]>([]);
  rowsRef.current = devicesQuery.data?.devices ?? rowsRef.current;
  useEffect(() => {
    const handler = () => {
      setVisibleMacs(window.localStorage, rowsRef.current.map((r) => String(r.devMac ?? '')));
    };
    window.addEventListener('beforeunload', handler);
    return () => window.removeEventListener('beforeunload', handler);
  }, []);

  const str = stringsQuery.data?.str ?? ((key: string) => key);

  const columns: ColumnDef<DeviceRow, unknown>[] = useMemo(() => visibleOrder.map((fieldIndex, i) => {
    const field = DEVICE_COLUMN_FIELDS[fieldIndex];
    // visibleOrder is computed from selectedColumns in the same order (see
    // computeVisibleColumnOrder), so the i-th visible column's label key is
    // simply selectedColumns[i] - no reverse lookup needed.
    const labelKey = selectedColumns[i];
    return {
      id: field,
      accessorFn: (row: DeviceRow) => row[field],
      header: labelKey ? str(labelKey) : field,
      enableSorting: true,
      cell: ({ row }) => {
        const value = row.original[field];
        switch (field) {
          case 'devName':
          case 'devFQDN':
            return <NameCell value={value} mac={String(row.original.devMac ?? '')} />;
          case 'devMac':
            return <MacCell value={value} />;
          case 'devLastIP':
            return <LastIpCell value={value} />;
          case 'devFirstConnection':
          case 'devLastConnection':
            return (
              <TimestampCell
                value={value}
                tz={settingsQuery.data?.timezone ?? 'Europe/Berlin'}
                locale={settingsQuery.data?.uiLocale ?? 'en-GB'}
              />
            );
          case 'devStatus':
            return (
              <StatusCell
                row={row.original}
                labels={{
                  online: str('Gen_Online'),
                  flapping: str('Gen_Flapping'),
                  sleeping: str('Gen_Sleeping'),
                  archived: str('Gen_Archived'),
                  down: str('Gen_Down'),
                  offline: str('Gen_Offline'),
                  newLabel: str('Gen_New'),
                }}
              />
            );
          case 'devFavorite':
            return <FavoriteCell value={value} />;
          case 'devIsRandomMac':
            return <RandomMacCell value={value} />;
          case 'devParentChildrenCount':
            return (
              <ChildrenCountCell
                value={value}
                devType={row.original.devType}
                mac={String(row.original.devMac ?? '')}
                networkDeviceTypesRaw={settingsQuery.data?.networkDeviceTypesRaw ?? ''}
                notNetworkDeviceLabel={str('Device_Table_Not_Network_Device')}
              />
            );
          default:
            return <RawCell value={value} />;
        }
      },
      // eslint-disable-next-line react-hooks/exhaustive-deps
    };
  }), [visibleOrder, selectedColumns, availableColumns, settingsQuery.data, str]);

  if (authQuery.isLoading) {
    return <p>Loading...</p>;
  }

  // Deliberately not localized through useStrings(): this path must render
  // even when settings/strings can't load (logged-out session), and it must
  // never trigger a GraphQL request (PRD Test 5).
  if (authQuery.isError || authFailed) {
    return <p>Not signed in. Open the main UI to log in.</p>;
  }

  if (settingsQuery.isError || stringsQuery.isError) {
    return <p>Failed to load settings or language strings. Try reloading the page.</p>;
  }

  if (settingsQuery.isLoading || !stringsQuery.data || pageSize === null || sorting === null) {
    return <p>Loading...</p>;
  }

  return (
    <div>
      <input
        type="search"
        aria-label="search devices"
        value={search}
        onChange={(e) => {
          setSearch(e.target.value);
          setPageIndex(0);
        }}
      />
      <DeviceDataGrid
        columns={columns}
        data={devicesQuery.data?.devices ?? []}
        totalCount={devicesQuery.data?.dbCount ?? 0}
        filteredCount={devicesQuery.data?.count ?? 0}
        sorting={sorting}
        onSortingChange={(next) => {
          setSorting(next);
          if (next.length === 0) return;
          const { id, desc } = next[0];
          const index = positionOfField(id, selectedColumns, availableColumns);
          const dir: 'asc' | 'desc' = desc ? 'desc' : 'asc';
          sortPositionRef.current = { index, dir };
          persistSortOrder(window.localStorage, index, dir);
          setPageIndex(0);
        }}
        pageIndex={pageIndex}
        pageSize={pageSize}
        pageSizeOptions={pageSizeOptions}
        onPageIndexChange={setPageIndex}
        onPageSizeChange={(size) => {
          setPageSizeState(size);
          persistPageSize(window.localStorage, size);
          setPageIndex(0);
        }}
        isLoading={devicesQuery.isLoading}
        isPlaceholderData={devicesQuery.isPlaceholderData}
        emptyStateText={str('Device_NoData_Title')}
        noMatchText={str('Device_NoMatch_Title')}
        infoText={(from, to, total) => `Showing ${from} to ${to} of ${total}`}
        getRowId={(row) => String(row.devMac ?? '')}
      />
    </div>
  );
}
