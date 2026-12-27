import { useQuery, keepPreviousData } from '@tanstack/react-query';
import { API_BASE } from '../shared/api';
import { authHeaders, isAuthFailureStatus, type AuthContext } from '../shared/auth';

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

/**
 * Builds the devices GraphQL query string for a given field list. Kept as a
 * plain function of `fields`, not a module-level constant, so this hook has
 * no knowledge of which page's column registry supplied them - see
 * useDevices()'s own docstring for why.
 * @param fields - the GraphQL field names to request per device.
 * @returns the full GraphQL query document.
 */
function buildDevicesQuery(fields: string[]): string {
  const gqlFields = Array.from(new Set(fields)).join('\n');
  return `
  query devices($options: PageQueryOptionsInput) {
    devices(options: $options) {
      devices {
        ${gqlFields}
      }
      count
      dbCount
    }
  }
`;
}

/**
 * Posts the Devices GraphQL query to /server/graphql - same query shape and
 * same variables.options as legacy's devices-table.js:255-304, but via the
 * direct path plugin pages already use instead of the PHP proxy
 * (query_graphql.php). Authenticated by whichever credential is available:
 * the Bearer token when there is one, otherwise the session cookie the
 * browser attaches itself. Disabled until one of them is confirmed, so no
 * GraphQL request is ever sent on a signed-out page. Keyed on
 * the full options object with `placeholderData: keepPreviousData` so the
 * table shows the previous page's rows while a new key loads instead of
 * blanking.
 *
 * `fields` is caller-supplied rather than imported from `pages/devices/
 * columns` - this hook lives in `hooks/`, implying it's reusable by a
 * future page (Events, Presence, ...), and importing a Devices-specific
 * column registry here would quietly defeat that the moment a second page
 * tried to reuse it with its own field set.
 * @param auth - the available credential; `ready: false` disables the query.
 * @param fields - the GraphQL field names to request per device (the
 *   caller's own column registry, e.g. `DEVICE_COLUMN_FIELDS` +
 *   `GRAPHQL_EXTRA_FIELDS` for the Devices page).
 * @param options - page/limit/sort/search/status/filters.
 * @returns the TanStack Query result for the `DevicesResult` page.
 */
export function useDevices(auth: AuthContext, fields: string[], options: DevicesQueryOptions) {
  return useQuery<DevicesResult>({
    queryKey: ['devices', fields, options],
    queryFn: async ({ signal }) => {
      const res = await fetch(`${API_BASE}/graphql`, {
        method: 'POST',
        credentials: 'same-origin',
        headers: authHeaders(auth.token, { 'Content-Type': 'application/json' }),
        body: JSON.stringify({
          operationName: null,
          query: buildDevicesQuery(fields),
          variables: { options },
        }),
        signal,
      });

      if (isAuthFailureStatus(res.status)) {
        throw new AuthError(res.status);
      }
      if (!res.ok) {
        throw new Error(`/server/graphql request failed: ${res.status}`);
      }

      const body = await res.json();
      // graphql_endpoint() (api_server_start.py) always returns HTTP 200,
      // even when the query itself failed - a GraphQL-spec error response
      // is `{"errors": [...]}`, with `data` present (possibly partial) or
      // entirely absent depending on which resolver failed. Checking only
      // `body.data.devices` and ignoring `errors` means a response with
      // both populated (a field-level resolver error alongside otherwise
      // valid data - e.g. one device's own malformed field) would read as
      // a clean success, silently showing wrong/incomplete rows.
      if (Array.isArray(body?.errors) && body.errors.length > 0) {
        // GraphQL's own error shape is {message, locations, path}[] - joining
        // the raw objects directly stringifies each to "[object Object]"
        // instead of its message.
        const messages = body.errors.map((e: { message?: string }) => e?.message ?? 'Unknown error').join('; ');
        throw new Error(`GraphQL error: ${messages}`);
      }
      if (!body?.data?.devices) {
        throw new Error('GraphQL response missing devices data');
      }
      return body.data.devices as DevicesResult;
    },
    enabled: auth.ready,
    staleTime: 0,
    placeholderData: keepPreviousData,
    retry: false,
  });
}
