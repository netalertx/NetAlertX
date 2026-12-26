import { useQuery } from '@tanstack/react-query';
import { QUERY_JSON_PHP_URL } from '../shared/api';

/** Raw per-status device counts, keyed by status token (e.g. `my_devices`, `all`, `down`). */
export type DeviceTotals = Record<string, number>;

/**
 * Fetches table_devices_tiles.json through query_json.php (same call as
 * legacy's devices-totals.js's getDevicesTotals()) - the per-status device
 * counts the Tiles component renders. Read-only, same res.ok/shape checks
 * as useSettings.ts.
 * @returns the TanStack Query result for the `DeviceTotals` counts object.
 */
export function useDeviceTiles() {
  return useQuery<DeviceTotals>({
    queryKey: ['device-tiles'],
    queryFn: async () => {
      const res = await fetch(
        `${QUERY_JSON_PHP_URL}?file=table_devices_tiles.json&nocache=${Date.now()}`,
        { credentials: 'same-origin' },
      );
      if (!res.ok) {
        throw new Error(`Failed to fetch table_devices_tiles.json: ${res.status}`);
      }
      const body = await res.json();
      if (!Array.isArray(body?.data) || typeof body.data[0] !== 'object' || body.data[0] === null) {
        throw new Error('table_devices_tiles.json response missing a valid data object');
      }
      return body.data[0] as DeviceTotals;
    },
    staleTime: 0,
  });
}
