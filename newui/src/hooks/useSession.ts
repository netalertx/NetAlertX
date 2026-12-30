import { useEffect } from 'react';
import { useQuery } from '@tanstack/react-query';
import {
  AUTH_SESSION_URL,
  authHeaders,
  parseSessionResponse,
  type SessionState,
} from '../shared/auth';

/** Query key for the session probe, so a successful login can invalidate it. */
export const SESSION_QUERY_KEY = ['auth-session'];

/**
 * Tracks whether this browser currently holds a valid session cookie.
 *
 * Uses the dedicated session-probe endpoint rather than poking a real
 * protected resource: a logged-out visitor hitting that endpoint is its
 * designed-for case and never raises an alert server-side, whereas the same
 * visitor's request reaching a protected resource with no credential is
 * exactly what the backend's intruder alert exists to flag.
 *
 * Deliberately not `staleTime: Infinity` - a cached-forever credential that
 * is never re-checked is the blind spot this hook exists to avoid. It
 * re-validates on initial load and whenever the tab regains visibility,
 * rather than on a continuous poll.
 * @returns the TanStack Query result for the current `SessionState`.
 */
export function useSession() {
  const query = useQuery<SessionState>({
    queryKey: SESSION_QUERY_KEY,
    queryFn: async () => {
      const res = await fetch(`${AUTH_SESSION_URL}?nocache=${Date.now()}`, {
        credentials: 'same-origin',
        headers: authHeaders(),
      });
      if (!res.ok) {
        throw new Error(`Session check failed: ${res.status}`);
      }
      return parseSessionResponse(await res.json());
    },
    staleTime: 0,
    retry: false,
  });

  const { refetch } = query;

  useEffect(() => {
    const onVisibilityChange = () => {
      if (document.visibilityState === 'visible') {
        void refetch();
      }
    };
    document.addEventListener('visibilitychange', onVisibilityChange);
    return () => document.removeEventListener('visibilitychange', onVisibilityChange);
  }, [refetch]);

  return query;
}
