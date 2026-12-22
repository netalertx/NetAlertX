import { useQuery, keepPreviousData } from '@tanstack/react-query';
import { API_BASE } from '../shared/api';
import { DEVICE_COLUMN_FIELDS, GRAPHQL_EXTRA_FIELDS } from '../pages/devices/columns';

export interface SortSpec {
  field: string;
  order: 'ASC' | 'DESC';
}

export interface DevicesQueryOptions {
  page: number;
  limit: number;
  sort: SortSpec[];
  search: string;
  status: string;
  filters: unknown[];
}

export interface DeviceRow {
  [field: string]: unknown;
}

export interface DevicesResult {
  devices: DeviceRow[];
  count: number;
  dbCount: number;
}

/** Thrown by useDevices' queryFn on a 401/403 response, so the caller can distinguish "signed out mid-session" from any other fetch failure. */
export class AuthError extends Error {
  status: number;

  constructor(status: number) {
    super('auth-failed');
    this.status = status;
  }
}

const GQL_FIELDS = Array.from(new Set([...DEVICE_COLUMN_FIELDS, ...GRAPHQL_EXTRA_FIELDS])).join('\n');

const DEVICES_QUERY = `
  query devices($options: PageQueryOptionsInput) {
    devices(options: $options) {
      devices {
        ${GQL_FIELDS}
      }
      count
      dbCount
    }
  }
`;

/**
 * Posts the Devices GraphQL query to /server/graphql with the Bearer token -
 * same query shape and same variables.options as legacy's
 * devices-table.js:255-304, but via the direct path plugin pages already
 * use instead of the PHP proxy (query_graphql.php) - see the PRD's "Data
 * path: Devices". Disabled until `token` is set, so no GraphQL request is
 * ever sent before the token query has succeeded (PRD Test 13). Keyed on
 * the full options object with `placeholderData: keepPreviousData` so the
 * table shows the previous page's rows while a new key loads instead of
 * blanking (PRD "Caching and freshness").
 * @param token - the Bearer token (undefined/null disables the query).
 * @param options - page/limit/sort/search/status/filters.
 * @returns the TanStack Query result for the `DevicesResult` page.
 */
export function useDevices(token: string | undefined | null, options: DevicesQueryOptions) {
  return useQuery<DevicesResult>({
    queryKey: ['devices', options],
    queryFn: async () => {
      const res = await fetch(`${API_BASE}/graphql`, {
        method: 'POST',
        credentials: 'same-origin',
        headers: {
          'Content-Type': 'application/json',
          Authorization: `Bearer ${token}`,
        },
        body: JSON.stringify({
          operationName: null,
          query: DEVICES_QUERY,
          variables: { options },
        }),
      });

      if (res.status === 401 || res.status === 403) {
        throw new AuthError(res.status);
      }

      const body = await res.json();
      return body.data.devices as DevicesResult;
    },
    enabled: Boolean(token),
    staleTime: 0,
    placeholderData: keepPreviousData,
    retry: false,
  });
}
