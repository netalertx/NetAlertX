import { useEffect, useMemo, useRef, useState } from 'react';
import type { ColumnDef, SortingState } from '@tanstack/react-table';
import { DeviceDataGrid } from '../../components/DeviceDataGrid';
import { useAuthToken } from '../../hooks/useAuthToken';
import { useSession } from '../../hooks/useSession';
import { LoginForm } from '../../components/LoginForm';
import type { AuthContext } from '../../shared/auth';
import { useSettings } from '../../hooks/useSettings';
import { useStrings } from '../../hooks/useStrings';
import { AuthError, useDevices, type DeviceRow } from '../../hooks/useDevices';
import { useDeviceTiles } from '../../hooks/useDeviceTiles';
import { useDeviceFilters } from '../../hooks/useDeviceFilters';
import { useDeviceOnlineHistory } from '../../hooks/useDeviceOnlineHistory';
import {
  computeTableColumnOrder,
  computeVisibleColumnOrder,
  DEVICE_COLUMN_FIELDS,
  DEVICES_GRAPHQL_FIELDS,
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
import { STATUS_VISUALS } from '../../shared/statusVisuals';
import { HoverCard } from '../../shared/HoverCard';
import { ToastProvider } from '../../shared/Toast';
import { ConfirmDialogProvider } from '../../shared/ConfirmDialog';
import { Tiles } from './Tiles';
import { OnlineHistoryChart } from './OnlineHistoryChart';
import { FilterDropdowns, type ColumnFilter } from './FilterDropdowns';
import { useScanEta } from './useScanEta';
import {
  ChildrenCountCell,
  CustomPropsCell,
  FavoriteCell,
  IconCell,
  IpOrderableCell,
  LastIpCell,
  MacCell,
  NameCell,
  ParentMacCell,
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
 * The Devices page: wires useAuthToken/useSettings/useStrings/useDevices
 * and the shared preferences module into <DeviceDataGrid> - this file is
 * the one place all of that comes together; everything it depends on is
 * its own module instead of being inlined here, so <DeviceDataGrid> stays
 * Devices-agnostic.
 */
export function DevicesPage() {
  const authQuery = useAuthToken();
  const sessionQuery = useSession();
  const [authFailed, setAuthFailed] = useState(false);
  // Set once a cookie login succeeds, and never unset: from that point on
  // the Bearer token (cached with staleTime: Infinity, via useAuthToken())
  // must never be sent again. is_authorized() checks Authorization first
  // regardless of cookie validity, so a stale/rejected token keeps being
  // sent and keeps being rejected - clearing or refetching the cached value
  // doesn't help, since useAuthToken()'s own source can hand back that exact
  // same (still-rejected) token again. A deliberate, permanent preference
  // for the credential the user just explicitly supplied, not an attempt
  // to resurrect the Bearer path.
  const [preferCookieAuth, setPreferCookieAuth] = useState(false);
  const token = (authFailed || preferCookieAuth) ? undefined : authQuery.data?.apiToken;

  // Bumped every time the active credential changes (a fresh cookie login).
  // CustomPropsCell's run_plugin/delete_dev/execution-queue calls capture
  // the generation active when they're dispatched and pass it back to
  // onAuthFailure below - a slow call whose auth-failure response arrives
  // after the user has already re-authenticated under a newer generation
  // must be ignored, not treated as "logged out again". A ref alongside the
  // state so the comparison in handleCustomPropsAuthFailure always reads the
  // latest value rather than the one closed over when that callback itself
  // was created.
  const [authGeneration, setAuthGeneration] = useState(0);
  const authGenerationRef = useRef(authGeneration);
  authGenerationRef.current = authGeneration;

  const handleCookieLoginSuccess = () => {
    setPreferCookieAuth(true);
    setAuthFailed(false);
    setAuthGeneration((g) => g + 1);
  };

  const handleCustomPropsAuthFailure = (dispatchedGeneration: number) => {
    if (dispatchedGeneration === authGenerationRef.current) {
      setAuthFailed(true);
    }
  };

  // Either credential authorizes a /server/* call: the Bearer token the PHP
  // bridge still supplies in this release, or the session cookie the login
  // endpoint issues (which the browser attaches on its own, so there is
  // nothing to pass down). `authFailed` - set when any /server/* call comes
  // back with an auth-failure status - clears both, which is what returns
  // the page to the sign-in form instead of retrying forever.
  const cookieAuthenticated = !authFailed && sessionQuery.data?.authenticated === true;
  const auth: AuthContext = { ready: Boolean(token) || cookieAuthenticated, token };
  const authResolved = !authQuery.isLoading && !sessionQuery.isLoading;

  const settingsQuery = useSettings();
  const stringsQuery = useStrings(settingsQuery.data?.uiLang);
  const tilesQuery = useDeviceTiles();
  const filtersQuery = useDeviceFilters();
  const onlineHistoryQuery = useDeviceOnlineHistory();
  const [columnFilters, setColumnFilters] = useState<ColumnFilter[]>([]);

  // Status from the URL hash, parsed once like legacy's getUrlAnchor().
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
      filters: columnFilters,
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [pageIndex, pageSize, sortField, sortPositionRef.current.dir, debouncedSearch, status, settingsQuery.data?.defaultPageSize, columnFilters]);

  // Gate on settings too, not just the token: until columns/page-size are
  // known, devicesOptions would use placeholder values (sort: [], the
  // fallback page size) - enabling the query before then would fire one
  // throwaway request with the wrong sort, immediately superseded by a
  // second, correctly-sorted one once settings arrive.
  const devicesQuery = useDevices(
    settingsQuery.data ? auth : { ready: false },
    DEVICES_GRAPHQL_FIELDS,
    devicesOptions,
  );

  useEffect(() => {
    if (devicesQuery.error instanceof AuthError) {
      setAuthFailed(true);
    }
  }, [devicesQuery.error]);

  // RTL: set dir/lang on the root element once the locale resolves - legacy
  // never does this, so there is no prior value to preserve.
  useEffect(() => {
    if (!stringsQuery.data) return;
    document.documentElement.lang = stringsQuery.data.langCode;
    document.documentElement.dir = stringsQuery.data.isRtl ? 'rtl' : 'ltr';
  }, [stringsQuery.data]);

  // Lets CustomPropsCell's delete_dev action call the current refetch()
  // without putting the whole devicesQuery object (a new reference on
  // every render) into the columns useMemo's deps - that would defeat its
  // memoization and recompute every column/cell closure on every fetch.
  const devicesQueryRef = useRef(devicesQuery);
  devicesQueryRef.current = devicesQuery;

  // ntx_visible_macs: written on beforeunload as the comma-joined MACs of
  // the currently shown rows, in display order.
  const rowsRef = useRef<DeviceRow[]>([]);
  rowsRef.current = devicesQuery.data?.devices ?? rowsRef.current;
  // Tracks whether this page ever received a single successful devices
  // response - a ref (not devicesQuery.data read directly in the handler
  // below) so the effect's closure doesn't need devicesQuery.data in its
  // dependency array to stay accurate.
  const everLoadedRef = useRef(false);
  if (devicesQuery.data) everLoadedRef.current = true;
  useEffect(() => {
    const handler = () => {
      // Skip the write entirely if this page never got a single successful
      // devices response (e.g. auth failed before useDevices() was ever
      // enabled) - rowsRef.current stays [] for the page's whole lifetime
      // in that case, and writing that empty list would overwrite the real
      // navigation context deviceDetails.php's prev/next buttons rely on,
      // one a prior legacy-page visit (or an earlier /newui/ visit this
      // session) correctly wrote there. An instance with a genuinely empty
      // device table writes [] too, but that's the correct answer there -
      // there's nothing to preserve a wrong value over.
      if (!everLoadedRef.current) return;
      setVisibleMacs(window.localStorage, rowsRef.current.map((r) => String(r.devMac ?? '')));
    };
    window.addEventListener('beforeunload', handler);
    return () => window.removeEventListener('beforeunload', handler);
  }, []);

  const str = stringsQuery.data?.str ?? ((key: string) => key);

  // Only refetches when the table is currently empty - the scanning->idle
  // transition this hook detects is dispatched regardless, but a table that
  // already has rows doesn't need disturbing (matches legacy's own
  // reasoning, devices-table.js:181-183).
  //
  // A transition arriving before the page's first devices fetch has
  // resolved can't just be dropped: that first fetch may have been reading
  // against the DB from before the scan committed (no guarantee a query
  // in flight observes a commit that lands mid-flight), so "the initial
  // load will populate it anyway" isn't guaranteed. Instead, record that a
  // transition happened and resolve it once the first fetch actually
  // settles - the populated-table case (rows.length > 0) still just clears
  // the flag with no refetch, matching the behavior above.
  const pendingScanFinishRef = useRef(false);
  const { etaLabel } = useScanEta(
    auth,
    settingsQuery.data?.hasEnabledDeviceScanners ?? false,
    {
      imminent: str('Device_NextScan_Imminent'),
      nextScanIn: str('Device_NextScan_In'),
      scanning: str('Device_Scanning'),
    },
    () => {
      // Only acts once the devices query has actually settled at least once
      // (rows !== undefined) - the SSE connection can legitimately process a
      // scanning->idle transition before the page's own first devices fetch
      // has resolved (race, not a timing bug to paper over): calling
      // refetch() on a query that hasn't completed its initial fetch yet
      // doesn't issue a second network request - TanStack Query dedupes it
      // into the already-in-flight one - so "table is empty" must mean
      // "settled with zero rows", not "hasn't loaded yet" (which needs a
      // pending flag, not a silent drop - see pendingScanFinishRef above).
      const rows = devicesQueryRef.current.data?.devices;
      if (rows === undefined) {
        pendingScanFinishRef.current = true;
        return;
      }
      if (rows.length === 0) {
        devicesQueryRef.current.refetch();
      }
    },
    () => setAuthFailed(true),
  );

  // Resolves a transition that arrived while the initial fetch was still
  // pending (see pendingScanFinishRef above), once that fetch settles.
  // Reads through devicesQueryRef (not devicesQuery directly) so the effect
  // only needs devicesQuery.data as a dependency, same reasoning as the
  // ref's own comment above.
  useEffect(() => {
    if (!pendingScanFinishRef.current) return;
    const rows = devicesQueryRef.current.data?.devices;
    if (rows === undefined) return;
    pendingScanFinishRef.current = false;
    if (rows.length === 0) {
      devicesQueryRef.current.refetch();
    }
  }, [devicesQuery.data]);

  // Looked up by ParentMacCell to resolve a parent device's own row (for
  // its badge/icon/hover data) - only devices on the current page can be
  // resolved this way, same limitation legacy's cache-only
  // getDevDataByMac() already has. Lowercased keys, matching the MAC-
  // casing convention already used elsewhere in this codebase.
  const macToRow = useMemo(
    () => new Map((devicesQuery.data?.devices ?? []).map((d) => [String(d.devMac ?? '').toLowerCase(), d])),
    [devicesQuery.data],
  );

  const columns: ColumnDef<DeviceRow, unknown>[] = useMemo(() => {
    const tz = settingsQuery.data?.timezone ?? 'Europe/Berlin';
    const locale = settingsQuery.data?.uiLocale ?? 'en-GB';
    // Resolved through STATUS_VISUALS' own labelKey per status (statusVisuals.ts)
    // rather than hardcoding each "Gen_X" key here again - that module is the
    // one place the status->key mapping lives. newLabel has no DeviceStatus
    // of its own (devIsNew is an orthogonal override, not a status) and stays
    // a direct str() call.
    const labels = {
      online: str(STATUS_VISUALS.online.labelKey),
      flapping: str(STATUS_VISUALS.flapping.labelKey),
      sleeping: str(STATUS_VISUALS.sleeping.labelKey),
      archived: str(STATUS_VISUALS.archived.labelKey),
      down: str(STATUS_VISUALS.down.labelKey),
      offline: str(STATUS_VISUALS.offline.labelKey),
      newLabel: str('Gen_New'),
    };
    return visibleOrder.map((fieldIndex, i) => {
      const field = DEVICE_COLUMN_FIELDS[fieldIndex];
      // visibleOrder is computed from selectedColumns in the same order
      // (see computeVisibleColumnOrder), so the i-th visible column's
      // label key is simply selectedColumns[i] - no reverse lookup needed.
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
              return (
                <NameCell
                  value={value}
                  mac={String(row.original.devMac ?? '')}
                  naLabel={str('Gen_NA')}
                  row={row.original}
                  tz={tz}
                  locale={locale}
                  labels={labels}
                />
              );
            case 'devMac':
              return <MacCell value={value} />;
            case 'devLastIP':
              return <LastIpCell value={value} httpsLabel={str('Systeminfo_Network_Secure_Connection')} />;
            case 'devIpLong':
              return <IpOrderableCell value={value} />;
            case 'devIcon':
              return <IconCell value={value} mac={String(row.original.devMac ?? '')} invalidIconLabel={str('Gen_InvalidIcon')} />;
            case 'devParentMAC':
              return <ParentMacCell value={value} macToRow={macToRow} tz={tz} locale={locale} labels={labels} naLabel={str('Gen_NA')} />;
            case 'devFirstConnection':
            case 'devLastConnection':
              return <TimestampCell value={value} tz={tz} locale={locale} />;
            case 'devStatus':
              return <StatusCell row={row.original} labels={labels} />;
            case 'devFavorite':
              return <FavoriteCell value={value} label={str('DevDetail_MainInfo_Favorite')} />;
            case 'devIsRandomMac':
              return <RandomMacCell value={value} label={str('DevDetail_EveandAl_RandomMAC')} />;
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
            case 'devCustomProps':
              return (
                <CustomPropsCell
                  value={value}
                  row={row.original}
                  token={token}
                  labels={{
                    cancel: str('Gen_Cancel'),
                    delete: str('Gen_Delete'),
                    okay: str('Gen_Okay'),
                    deleteTitle: str('DevDetail_button_Delete'),
                    deleteAsk: str('DevDetail_button_Delete_ask'),
                    runTriggered: str('Device_CustomProp_RunTriggered'),
                    deviceDeleted: str('BackDevices_DBTools_DelDev_a'),
                    unknownError: str('Gen_UnknownError'),
                    errorPrefix: str('Gen_Error'),
                  }}
                  invalidIconLabel={str('Gen_InvalidIcon')}
                  onAuthFailure={handleCustomPropsAuthFailure}
                  authGeneration={authGeneration}
                  onDeviceDeleted={() => {
                    devicesQueryRef.current.refetch();
                    // Best-effort, not a guarantee: the tiles data source is
                    // a static snapshot the backend only regenerates on its
                    // regular periodic tick (confirmed: a delete's
                    // update_api action doesn't force-regenerate it any
                    // sooner - see cells.tsx's delete_dev handler) - this
                    // refetch just gives the counts a chance to already be
                    // fresh if that tick landed in between, not a promise
                    // they will be.
                    tilesQuery.refetch();
                  }}
                />
              );
            default:
              return <RawCell value={value} />;
          }
        },
      };
    });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [visibleOrder, selectedColumns, availableColumns, settingsQuery.data, str, macToRow, token, authGeneration]);

  if (!authResolved) {
    return <p>Loading...</p>;
  }

  // This path must render even when settings can't load (a logged-out
  // session) and it must never trigger a GraphQL request. The sign-in
  // form's own first line (Login_Box, "Enter your password") already says
  // "you need to sign in" - no separate headline repeats it. The locale
  // files are plain static JSON served straight by nginx, so they resolve
  // on a signed-out page too, independently of settings - but the brief
  // window before that fetch resolves still needs its own visible state
  // rather than silently rendering nothing.
  if (!auth.ready) {
    return (
      // Bootstrap's own grid (already loaded by index.html) keeps the form at
      // a readable width instead of stretching the inputs across the viewport -
      // no new stylesheet for a single form.
      <div className="row newui-login">
        <div className="col-sm-4">
          {stringsQuery.data ? (
            <LoginForm
              strings={stringsQuery.data}
              onSuccess={handleCookieLoginSuccess}
            />
          ) : stringsQuery.isError ? (
            // See App.tsx's identical branch - the language fetch itself is
            // what failed here, so str()/LoginForm's own strings have
            // nothing to render from; a hardcoded, bootstrap-safe message
            // is the only option. Without this, exhausting stringsQuery's
            // retries would leave this page on "Loading..." forever with
            // no way to reach the sign-in form.
            <>
              <p>Could not load the sign-in page. Try again.</p>
              <button type="button" onClick={() => stringsQuery.refetch()}>Retry</button>
            </>
          ) : (
            <p>Loading...</p>
          )}
        </div>
      </div>
    );
  }

  if (settingsQuery.isError || stringsQuery.isError) {
    return <p>Failed to load settings or language strings. Try reloading the page.</p>;
  }

  if (settingsQuery.isLoading || !stringsQuery.data || pageSize === null || sorting === null) {
    return <p>Loading...</p>;
  }

  // A non-auth devices-query failure (GraphQL server error, network blip) -
  // AuthError is excluded here since it already redirects to the "Not
  // signed in" branch above on the next render, once the effect above sets
  // authFailed.
  //
  // Deliberately never hard-replaces the page below, for either data state:
  // - If a prior successful page is still cached for *this exact query key*
  //   (e.g. the user is re-fetching in the background), TanStack Query keeps
  //   showing it - hard-replacing would throw away rows the user can
  //   currently see and was just interacting with.
  // - If this is a brand-new key that has never succeeded (a page/sort/
  //   search change that then fails), `devicesQuery.data` is undefined and
  //   there's nothing to show - but the search input and grid controls must
  //   stay mounted and usable regardless, or the user has no way to change
  //   the search/sort/page to escape a persistently failing request short
  //   of a full page reload.
  const isNonAuthDevicesError = devicesQuery.isError && !(devicesQuery.error instanceof AuthError);

  return (
    <ToastProvider>
      <ConfirmDialogProvider>
        <div>
          {tilesQuery.data && (
            <Tiles
              totals={tilesQuery.data}
              hideEmptyTiles={settingsQuery.data?.hideEmptyTiles ?? false}
              shownCards={settingsQuery.data?.shownCards ?? []}
              str={str}
            />
          )}
          {/* A failed auxiliary panel (tiles/chart/filters) must not just
              vanish with no trace - the working table below stays usable
              regardless, but silently omitting the panel is indistinguishable
              from "nothing to show here" (UX: never omit information). */}
          {tilesQuery.isError && (
            <p>{str('Device_LoadError')}{' '}
              <button type="button" onClick={() => tilesQuery.refetch()}>{str('Gen_Retry')}</button>
            </p>
          )}
          {onlineHistoryQuery.data && (
            <OnlineHistoryChart
              rows={onlineHistoryQuery.data}
              presenceStats={settingsQuery.data?.presenceStats ?? []}
              tz={settingsQuery.data?.timezone ?? 'Europe/Berlin'}
              locale={settingsQuery.data?.uiLocale ?? 'en-GB'}
              str={str}
            />
          )}
          {onlineHistoryQuery.isError && (
            <p>{str('Device_LoadError')}{' '}
              <button type="button" onClick={() => onlineHistoryQuery.refetch()}>{str('Gen_Retry')}</button>
            </p>
          )}
          {filtersQuery.isError && (
            <p>{str('Device_LoadError')}{' '}
              <button type="button" onClick={() => filtersQuery.refetch()}>{str('Gen_Retry')}</button>
            </p>
          )}
          {filtersQuery.data && (
            <FilterDropdowns
              rows={filtersQuery.data}
              columnsFilters={settingsQuery.data?.columnsFilters ?? []}
              str={str}
              onFilterChange={(filters) => {
                setColumnFilters(filters);
                setPageIndex(0);
              }}
            />
          )}
          <input
            type="search"
            aria-label={str('Gen_Search')}
            value={search}
            onChange={(e) => {
              setSearch(e.target.value);
              setPageIndex(0);
            }}
          />
          {etaLabel && <small className="text-muted" id="nextScanEta">{etaLabel}</small>}
          {/* Surfaced next to the table, not instead of it - whether or not
              devicesQuery.data exists for this key (see the comment above the
              isNonAuthDevicesError assignment) - and deliberately not folded
              into DeviceDataGrid's isPlaceholderData prop below:
              that prop also drives `busy`, which disables the sort headers,
              pager buttons and page-size select - exactly the controls a user
              would want to use to get off the failing page/sort/search back
              onto one that still works. Only the real TanStack Query
              placeholder-data signal should gate those. */}
          {isNonAuthDevicesError && (
            <p>
              {str('Device_LoadError')}{' '}
              <button type="button" onClick={() => devicesQuery.refetch()}>{str('Gen_Retry')}</button>
            </p>
          )}
          {/* Wraps only DeviceDataGrid, not the search input above - NameCell
              and ParentMacCell (rendered inside it) are the only consumers of
              useHoverCardTrigger(). */}
          <HoverCard
            labels={{
              status: str('Device_TableHead_Status'),
              ip: str('DevDetail_SessionTable_IP'),
              mac: str('DevDetail_MainInfo_mac'),
              vendor: str('Device_TableHead_Vendor'),
              type: str('Device_TableHead_Type'),
              firstSeen: str('Device_TableHead_FirstSession'),
              lastSeen: str('Device_TableHead_LastSession'),
              relationship: str('Device_TableHead_ParentRelType'),
            }}
          >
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
              hasError={isNonAuthDevicesError}
              emptyStateText={str('Device_NoData_Title')}
              noMatchText={str('Device_NoMatch_Title')}
              loadingText={str('Loading')}
              infoText={(from, to, total) => str('Device_Table_info')
                .replace('_START_', String(from))
                .replace('_END_', String(to))
                .replace('_TOTAL_', String(total))}
              pageSizeLabel={str('Gen_PageSize')}
              prevPageLabel={str('Gen_Prev')}
              nextPageLabel={str('Gen_Next')}
              getRowId={(row) => String(row.devMac ?? '')}
            />
          </HoverCard>
        </div>
      </ConfirmDialogProvider>
    </ToastProvider>
  );
}
