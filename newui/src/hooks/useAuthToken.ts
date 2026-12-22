import { useQuery } from '@tanstack/react-query';
import { APP_CONFIG_PHP_URL } from '../shared/api';

export interface AuthToken {
  apiToken: string;
  graphqlPort: number;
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
      const parsed = body as { api_token?: unknown; graphql_port?: unknown };
      if (!parsed || typeof parsed.api_token !== 'string' || parsed.api_token === '') {
        throw new Error('not-signed-in');
      }
      return {
        apiToken: parsed.api_token,
        graphqlPort: typeof parsed.graphql_port === 'number' ? parsed.graphql_port : 20212,
      };
    },
    staleTime: Infinity,
    retry: false,
  });
}
