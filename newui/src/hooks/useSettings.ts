import { useQuery } from '@tanstack/react-query';
import { QUERY_JSON_PHP_URL } from '../shared/api';
import { AVAILABLE_COLUMN_KEYS } from '../pages/devices/columns';

export interface DeviceSettings {
  selectedColumns: string[];
  availableColumns: string[];
  defaultPageSize: number;
  uiLang: string;
  timezone: string;
  uiLocale: string;
  /** Raw NETWORK_DEVICE_TYPES setValue string, needed by the Children-count cell (ported substring check, devices-table.js:417). */
  networkDeviceTypesRaw: string;
  /** UI_ENABLE_NEWUI - the rollout toggle (story 03). Any value other than the literal 'True' is treated as off. */
  enableNewUi: boolean;
}

interface SettingsRow {
  setKey: string;
  setValue: string;
  setOptions: string;
}

/**
 * Parses the backend's Python-repr list-of-strings format
 * (`"['a', 'b']"`) into a string array, the same shape devices-init.js's
 * `JSON.parse(value.replace(/'/g,'"'))` produces for well-formed input, but
 * without throwing on malformed input - this is the spike's only parser for
 * that format and it must stay read-only (PRD Test 15: "falls back to the
 * default order without throwing, and nothing is written").
 * @param value - the raw setValue string (e.g. "UI_device_columns"'s value), or absent.
 * @returns the parsed string array, or null if absent/malformed.
 */
function parsePyList(value: string | undefined | null): string[] | null {
  if (!value) return null;
  try {
    const asJson = value.replace(/'/g, '"');
    const parsed = JSON.parse(asJson);
    if (!Array.isArray(parsed) || !parsed.every((v) => typeof v === 'string')) {
      return null;
    }
    return parsed;
  } catch {
    return null;
  }
}

/**
 * Fetches table_settings.json through query_json.php (same call as
 * legacy's cache.js:218/cacheSettings) and picks out the Devices-table
 * relevant settings - see the PRD's "Data path: Settings". This is the only
 * place in the app that calls query_json.php?file=table_settings.json
 * (structural test, test/dry.test.ts). Read-only: never writes a setting,
 * never normalizes a malformed value back to the server - an absent or
 * invalid value falls back to an in-memory default only (PRD Test 15).
 * @returns the TanStack Query result for the `DeviceSettings`.
 */
export function useSettings() {
  return useQuery<DeviceSettings>({
    queryKey: ['settings'],
    queryFn: async () => {
      const res = await fetch(
        `${QUERY_JSON_PHP_URL}?file=table_settings.json&nocache=${Date.now()}`,
        { credentials: 'same-origin' },
      );
      // A password-protected instance's security.php redirects an
      // unauthenticated request to the login page - fetch follows that
      // transparently (res.ok stays true), and the HTML body fails
      // res.json() below with its own SyntaxError, which already
      // propagates as a query error. This check instead catches the other
      // failure shape: query_json.php returning a non-2xx status with a
      // *valid* JSON error body (e.g. 404 "File not found" if
      // table_settings.json hasn't been written yet) - without it, that
      // parsed-but-wrong-status body silently becomes an empty `rows`
      // below and every setting falls back to its in-memory default
      // (including UI_ENABLE_NEWUI reading as off) instead of surfacing
      // as a real failure.
      if (!res.ok) {
        throw new Error(`Failed to fetch table_settings.json: ${res.status}`);
      }
      const body = await res.json();
      // A 200 OK with a missing/malformed `data` array (table_settings.json
      // itself corrupted on disk, not a status-code failure) must also
      // surface as an error, not silently become "every setting absent" -
      // same reasoning as the res.ok check above, a different failure
      // shape. This is distinct from a missing *field* within an otherwise
      // valid rows array, which keeps defaulting per-field below (PRD Test
      // 15: read-only fallback, never written back).
      if (!Array.isArray(body?.data)) {
        throw new Error('table_settings.json response missing a valid data array');
      }
      const rows: SettingsRow[] = body.data;
      const byKey = new Map(rows.map((r) => [r.setKey, r]));

      const columnsRow = byKey.get('UI_device_columns');
      const availableColumns = parsePyList(columnsRow?.setOptions) ?? AVAILABLE_COLUMN_KEYS;
      const selectedColumns = parsePyList(columnsRow?.setValue) ?? availableColumns;

      const pageSizeRaw = byKey.get('UI_DEFAULT_PAGE_SIZE')?.setValue;
      const parsedPageSize = parseInt(pageSizeRaw ?? '', 10);
      const defaultPageSize = Number.isFinite(parsedPageSize) && parsedPageSize > 0 ? parsedPageSize : 10;

      return {
        selectedColumns,
        availableColumns,
        defaultPageSize,
        uiLang: byKey.get('UI_LANG')?.setValue || 'English (en_us)',
        timezone: byKey.get('TIMEZONE')?.setValue || 'Europe/Berlin',
        uiLocale: byKey.get('UI_LOCALE')?.setValue || 'en-GB',
        networkDeviceTypesRaw: byKey.get('NETWORK_DEVICE_TYPES')?.setValue || '',
        enableNewUi: byKey.get('UI_ENABLE_NEWUI')?.setValue === 'True',
      };
    },
    staleTime: Infinity,
  });
}
