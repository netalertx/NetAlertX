// Covers the shared auth primitives: the single auth-failure-status helper
// (so a future 401-vs-403 split is a one-line change rather than a scattered
// `=== 403`), the header set every /server/* call carries, and the parsing of
// the session-probe response.
import { describe, expect, it } from 'vitest';
import {
  authHeaders,
  isAuthFailureStatus,
  parseSessionResponse,
  UI_CSRF_HEADER,
} from '../src/shared/auth';

describe('isAuthFailureStatus', () => {
  it('treats the backend\'s only auth-failure status as a failure', () => {
    // openapi/validation.py returns 403 for every auth_callable failure.
    expect(isAuthFailureStatus(403)).toBe(true);
  });

  it('also treats 401 as a failure, for a future split', () => {
    expect(isAuthFailureStatus(401)).toBe(true);
  });

  it('does not treat any other status as an auth failure', () => {
    for (const status of [200, 204, 400, 404, 415, 422, 429, 500, 502]) {
      expect(isAuthFailureStatus(status)).toBe(false);
    }
  });
});

describe('authHeaders', () => {
  it('always carries the custom CSRF header', () => {
    expect(authHeaders()[UI_CSRF_HEADER]).toBe('1');
    expect(authHeaders('abc')[UI_CSRF_HEADER]).toBe('1');
  });

  it('adds a Bearer header only when a token is available', () => {
    expect(authHeaders('abc').Authorization).toBe('Bearer abc');
    expect(authHeaders().Authorization).toBeUndefined();
    expect(authHeaders(undefined).Authorization).toBeUndefined();
    expect(authHeaders(null).Authorization).toBeUndefined();
    expect(authHeaders('').Authorization).toBeUndefined();
  });

  it('merges extra headers without letting them drop the CSRF header', () => {
    const headers = authHeaders('abc', { 'Content-Type': 'application/json' });
    expect(headers['Content-Type']).toBe('application/json');
    expect(headers[UI_CSRF_HEADER]).toBe('1');
  });
});

describe('parseSessionResponse', () => {
  it('reads an authenticated session', () => {
    expect(parseSessionResponse({ authenticated: true, username: 'admin' })).toEqual({
      authenticated: true,
      username: 'admin',
    });
  });

  it('reads an unauthenticated session', () => {
    expect(parseSessionResponse({ authenticated: false })).toEqual({ authenticated: false });
  });

  it('treats any unexpected body as unauthenticated rather than throwing', () => {
    for (const body of [null, undefined, 'nope', 42, [], {}, { authenticated: 'yes' }]) {
      expect(parseSessionResponse(body)).toEqual({ authenticated: false });
    }
  });

  it('ignores a non-string username on an authenticated body', () => {
    expect(parseSessionResponse({ authenticated: true, username: 7 })).toEqual({ authenticated: true });
  });
});
