import { useQuery } from '@tanstack/react-query';
import { APP_CONFIG_PHP_URL } from '../shared/api';

export interface AuthToken {
  apiToken: string;
}

/**
 * Fetches the Bearer token from app_config.php (same call as legacy's
 * cache.js:161/cacheApiConfig) - see the PRD's "Data path: Token". This is
 * the only place in the app that calls app_config.php (structural test,
 * test/dry.test.ts). The token lives only in TanStack Query's in-memory
 * cache - never written to localStorage (epic decision 2's boundary; PRD
 * "Caching and freshness": "Token in memory only"). No retry: a logged-out
 * user should see the signed-out message immediately, not after retries.
 * @returns the TanStack Query result for the `AuthToken`.
 */
export function useAuthToken() {
  return useQuery<AuthToken>({
    queryKey: ['auth-token'],
    queryFn: async () => {
      const res = await fetch(`${APP_CONFIG_PHP_URL}?nocache=${Date.now()}`, {
        credentials: 'same-origin',
      });
      let body: unknown;
      try {
        body = await res.json();
      } catch {
        throw new Error('not-signed-in');
      }
      // app_config.php's response also carries graphql_port, but nginx's
      // /server/ proxy already resolves the backend port server-side (see
      // shared/api.ts) - nothing in newui/ needs the browser to know it, so
      // it's deliberately not parsed/exposed here.
      const parsed = body as { api_token?: unknown };
      if (!parsed || typeof parsed.api_token !== 'string' || parsed.api_token === '') {
        throw new Error('not-signed-in');
      }
      return {
        apiToken: parsed.api_token,
      };
    },
    staleTime: Infinity,
    retry: false,
  });
}
