import { useQuery } from '@tanstack/react-query';
import { QUERY_JSON_PHP_URL } from '../shared/api';

/** One row of table_devices_filters.json: a distinct value seen for a filterable column. */
export interface DeviceFilterRow {
  columnName: string;
  columnValue: string;
  columnLabel: string;
}

/**
 * Fetches table_devices_filters.json through query_json.php (same call as
 * legacy's devices-filters.js's initFilters()) - the raw per-column distinct
 * value rows FilterDropdowns shapes into dropdowns. Read-only, same
 * res.ok/shape checks as useSettings.ts.
 * @returns the TanStack Query result for the raw `DeviceFilterRow[]`.
 */
export function useDeviceFilters() {
  return useQuery<DeviceFilterRow[]>({
    queryKey: ['device-filters'],
    queryFn: async () => {
      const res = await fetch(
        `${QUERY_JSON_PHP_URL}?file=table_devices_filters.json&nocache=${Date.now()}`,
        { credentials: 'same-origin' },
      );
      if (!res.ok) {
        throw new Error(`Failed to fetch table_devices_filters.json: ${res.status}`);
      }
      const body = await res.json();
      if (!Array.isArray(body?.data)) {
        throw new Error('table_devices_filters.json response missing a valid data array');
      }
      return body.data as DeviceFilterRow[];
    },
    staleTime: 0,
  });
}
