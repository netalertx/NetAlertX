// Shared auth primitives for every direct-to-backend (/server/*) call: the
// required CSRF header, the Bearer header when a token is available, and the
// one place the app decides what "the backend rejected my credential" looks
// like. Deliberately a single module so a future 401-vs-403 split, or a
// change to the header name, is one edit rather than a scattered search.
import { API_BASE } from './api';

/** Header the backend requires on every cookie-authenticated request (api_server_start.py's UI_CSRF_HEADER). */
export const UI_CSRF_HEADER = 'X-NetAlertX-UI';

// Built on API_BASE so the /server prefix stays in exactly one place.
/** Establishes a session and returns the session cookie. */
export const AUTH_LOGIN_URL = `${API_BASE}/api/auth/login`;
/** Clears this browser's session cookie. */
export const AUTH_LOGOUT_URL = `${API_BASE}/api/auth/logout`;
/** Reports whether this browser currently holds a valid session. */
export const AUTH_SESSION_URL = `${API_BASE}/api/auth/session`;

/** Shape of what the session-probe endpoint reports back. */
export interface SessionState {
  authenticated: boolean;
  username?: string;
}

/**
 * Whether a credential is available for /server/* calls, and which one.
 *
 * `ready` is what every data hook gates on, deliberately not the token's own
 * presence: a valid session cookie authenticates a request with no token at
 * all, and the browser attaches it without the app doing anything.
 */
export interface AuthContext {
  ready: boolean;
  token?: string;
}

/**
 * Whether a response status means "the backend did not accept my credential".
 *
 * Every auth_callable failure returns 403 today (openapi/validation.py), and
 * there is no permission/role concept yet, so 403 genuinely does mean "not
 * authenticated". 401 is accepted too so the single call site below is already
 * correct if that ever changes. Routing every check through this one helper is
 * the point: if a real 401-vs-403 split is introduced (403 also meaning
 * "authenticated but not allowed to do X"), only this function changes, rather
 * than every inline comparison starting to log a legitimate user out on a
 * permission denial.
 * @param status - the HTTP status of a /server/* response.
 * @returns true when the status means the credential was not accepted.
 */
export function isAuthFailureStatus(status: number): boolean {
  return status === 401 || status === 403;
}

/**
 * Builds the header set for a /server/* request.
 *
 * The custom CSRF header is always present: it is required whenever the
 * request authenticates via the session cookie, and is simply ignored on the
 * Bearer path, so there is no state to branch on. The Bearer header is added
 * only while a token is actually available - without one the request still
 * authenticates, via the session cookie the browser attaches itself.
 * @param token - the API token, when one is available.
 * @param extra - any additional headers (e.g. Content-Type) to merge in.
 * @returns the headers to pass to fetch().
 */
export function authHeaders(
  token?: string | null,
  extra?: Record<string, string>,
): Record<string, string> {
  const headers: Record<string, string> = { ...extra, [UI_CSRF_HEADER]: '1' };
  if (token) {
    headers.Authorization = `Bearer ${token}`;
  }
  return headers;
}

/**
 * Reads the session-probe endpoint's body into a `SessionState`.
 *
 * Any unexpected shape reads as "not authenticated" rather than throwing - the
 * logged-out case is this endpoint's normal case, and a malformed body must
 * not be indistinguishable from a network error to the caller.
 * @param body - the parsed JSON body of a GET /api/auth/session response.
 * @returns the session state the body describes.
 */
export function parseSessionResponse(body: unknown): SessionState {
  if (!body || typeof body !== 'object' || Array.isArray(body)) {
    return { authenticated: false };
  }
  const parsed = body as { authenticated?: unknown; username?: unknown };
  if (parsed.authenticated !== true) {
    return { authenticated: false };
  }
  return typeof parsed.username === 'string' && parsed.username !== ''
    ? { authenticated: true, username: parsed.username }
    : { authenticated: true };
}
