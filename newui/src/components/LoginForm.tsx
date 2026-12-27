import { useState } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import { AUTH_LOGIN_URL, authHeaders } from '../shared/auth';
import { SESSION_QUERY_KEY } from '../hooks/useSession';
import type { Strings } from '../hooks/useStrings';

/** HTTP status the login endpoint returns once the per-IP limiter has tripped. */
const RATE_LIMITED_STATUS = 429;

/**
 * Sign-in form for the direct-to-backend path, posting to the login endpoint
 * and relying on the session cookie it returns for subsequent /server/* calls.
 *
 * The password field is submitted even when empty: with password protection
 * disabled the backend issues a session without checking any credential, and
 * the browser is deliberately never told which mode the instance is in (that
 * check is server-side only, so nothing a caller supplies can influence it).
 * @param strings - resolved strings from `useStrings()`; the locale files are
 *   plain static JSON, so they load on a signed-out page too.
 * @param onSuccess - called after a successful sign-in, so the caller can drop
 *   whatever signed-out state it was holding.
 */
export function LoginForm({ strings, onSuccess }: { strings: Strings; onSuccess: () => void }) {
  const str = strings.str;
  const queryClient = useQueryClient();
  const [username, setUsername] = useState('admin');
  const [password, setPassword] = useState('');
  const [submitting, setSubmitting] = useState(false);
  const [errorKey, setErrorKey] = useState<string | null>(null);

  const handleSubmit = async (event: React.FormEvent) => {
    event.preventDefault();
    setSubmitting(true);
    setErrorKey(null);
    try {
      const res = await fetch(AUTH_LOGIN_URL, {
        method: 'POST',
        credentials: 'same-origin',
        headers: authHeaders(undefined, { 'Content-Type': 'application/json' }),
        body: JSON.stringify({ username, password }),
      });

      if (res.ok) {
        setPassword('');
        await queryClient.invalidateQueries({ queryKey: SESSION_QUERY_KEY });
        onSuccess();
        return;
      }
      if (res.status === RATE_LIMITED_STATUS) {
        setErrorKey('Login_Too_Many');
        return;
      }
      setErrorKey('Login_Failed');
    } catch {
      // A rejected fetch() is a network/transport failure, a different thing
      // from the backend rejecting the credential - say so rather than
      // telling the user their password was wrong.
      setErrorKey('Login_Error');
    } finally {
      setSubmitting(false);
    }
  };

  return (
    // form-group/form-control/text-red come from the Bootstrap/AdminLTE chain
    // index.html already loads, and are the same classes legacy's own login
    // form uses - reused rather than adding a parallel stylesheet for one form.
    <form className="newui-login-form" onSubmit={handleSubmit}>
      <p>{str('Login_Box')}</p>
      <div className="form-group">
        <label htmlFor="newui-login-username">{str('Login_Username')}</label>
        <input
          id="newui-login-username"
          className="form-control"
          type="text"
          name="username"
          autoComplete="username"
          value={username}
          onChange={(e) => setUsername(e.target.value)}
        />
      </div>
      <div className="form-group">
        <label htmlFor="newui-login-password">{str('Login_Psw-box')}</label>
        <input
          id="newui-login-password"
          className="form-control"
          type="password"
          name="password"
          autoComplete="current-password"
          value={password}
          onChange={(e) => setPassword(e.target.value)}
        />
      </div>
      <button type="submit" className="btn btn-primary" disabled={submitting}>
        {str('Login_Submit')}
      </button>
      {errorKey && <p role="alert" className="newui-login-error text-red">{str(errorKey)}</p>}
    </form>
  );
}
