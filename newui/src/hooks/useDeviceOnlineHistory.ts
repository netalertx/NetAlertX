import { useQuery } from '@tanstack/react-query';
import { QUERY_JSON_PHP_URL } from '../shared/api';

/** One row of table_online_history.json: device-status counts for one scan. */
export interface OnlineHistoryRow {
  scanDate: string;
  onlineDevices: number;
  downDevices: number;
  offlineDevices: number;
  archivedDevices: number;
}

/**
 * Fetches table_online_history.json through query_json.php (same call as
 * legacy's graph_online_history.php's initOnlineHistoryGraph()) - the raw
 * per-scan status-count rows the device-presence chart renders. Read-only,
 * same res.ok/shape checks as useSettings.ts.
 * @returns the TanStack Query result for the raw `OnlineHistoryRow[]`.
 */
export function useDeviceOnlineHistory() {
  return useQuery<OnlineHistoryRow[]>({
    queryKey: ['device-online-history'],
    queryFn: async () => {
      const res = await fetch(
        `${QUERY_JSON_PHP_URL}?file=table_online_history.json&nocache=${Date.now()}`,
        { credentials: 'same-origin' },
      );
      if (!res.ok) {
        throw new Error(`Failed to fetch table_online_history.json: ${res.status}`);
      }
      const body = await res.json();
      if (!Array.isArray(body?.data)) {
        throw new Error('table_online_history.json response missing a valid data array');
      }
      return body.data as OnlineHistoryRow[];
    },
    staleTime: 0,
  });
}
