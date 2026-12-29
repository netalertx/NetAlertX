import { useState } from 'react';
import { DevicesPage } from './pages/devices/DevicesPage';
import { useSettings } from './hooks/useSettings';
import { useStrings } from './hooks/useStrings';
import { useSession } from './hooks/useSession';
import { LoginForm } from './components/LoginForm';
import { ExperimentalBanner } from './shared/ExperimentalBanner';
import { AUTH_LOGOUT_URL, authHeaders } from './shared/auth';
import { LEGACY_LOGOUT_URL } from './shared/api';

/**
 * Root component: a single page, the Devices table (no router). Gated by
 * `UI_ENABLE_NEWUI`: off shows a plain disabled message instead of the
 * table, even when reached by direct URL, since typing the URL is the only
 * way this page is reached at all. The gate and the experimental banner are
 * one mechanism, not two independently toggleable ones.
 *
 * `<DevicesPage>` is mounted only once `enableNewUi` is known to be
 * explicitly `true` - never during the settings-loading window, even
 * briefly, since `DevicesPage`'s own query would otherwise be reachable one
 * render before this gate catches up and unmounts it. Rendering nothing
 * while settings are still loading also avoids a flash of the disabled
 * message on an enabled instance while settings resolve.
 *
 * `settingsQuery.isError` is checked separately from "still loading" - both
 * leave `settingsQuery.data` undefined, but they are not the same state.
 * The most common real cause is a password-protected instance:
 * `useSettings()`'s fetch hits `security.php`'s session gate and either
 * follows a redirect to the login page's HTML (failing `res.json()` with a
 * `SyntaxError`) or gets a non-2xx status (`useSettings.ts`'s own `res.ok`
 * check). Whether that failure means "show the sign-in form" or "a real
 * backend problem" is decided by `useSession()` - the cheap, dedicated "is
 * there a valid cookie" probe, never settings - not by the settings failure
 * itself, since an operator who's already authenticated via the cookie
 * shouldn't be told to sign in again just because some other setting failed
 * to load. `useStrings()` is never gated on `settingsQuery.data?.uiLang`
 * being defined - it already falls back to English when `uiLang` is absent
 * (`parseLangCode()`'s own default), so it resolves independently of
 * whether settings ever load, which is what lets the sign-in form render
 * localized text on a signed-out page.
 */
export function App() {
  const settingsQuery = useSettings();
  const sessionQuery = useSession();
  const stringsQuery = useStrings(settingsQuery.data?.uiLang);
  const str = stringsQuery.data?.str ?? ((key: string) => key);
  const [logoutError, setLogoutError] = useState(false);

  // AUTH_LOGOUT_URL/the real /api/auth/logout route have existed since this
  // story's auth work landed with no caller anywhere in newui/ - a visitor
  // who signed in via <LoginForm> had no way to sign out again. Reusing
  // About_Exit (legacy's own "Sign out" button text) rather than a new key.
  //
  // Also hits LEGACY_LOGOUT_URL: /api/auth/logout only clears this browser's
  // netalertx_session cookie - it has no way to end the separate PHP session
  // security.php's cookie bridge may have already established. Without this,
  // the bridge would just re-authenticate the PHP session on the next
  // legacy-page load even though the new UI's own session is gone. The two
  // calls are independent (different session stores entirely), so a
  // non-2xx/thrown result from either one is treated as a failed sign-out
  // overall - completing it halfway (clearing one session but not the
  // other) is worse than asking the visitor to retry the whole thing.
  const handleLogout = async () => {
    setLogoutError(false);
    let apiOk = false;
    let legacyOk = false;
    try {
      const [apiRes, legacyRes] = await Promise.all([
        fetch(AUTH_LOGOUT_URL, { method: 'POST', credentials: 'same-origin', headers: authHeaders() }),
        // security.php's logout handler has no way to issue this browser a
        // PHP-session CSRF token (it was never exposed to newui/ anywhere) -
        // the same custom header authHeaders() already attaches for the
        // cookie-auth CSRF check is accepted here too, since a plain
        // cross-site GET/form link (the thing this check exists to block)
        // can't set a custom header at all, same-origin or not.
        fetch(LEGACY_LOGOUT_URL, { credentials: 'same-origin', headers: authHeaders() }),
      ]);
      apiOk = apiRes.ok;
      legacyOk = legacyRes.ok;
    } catch {
      // A network-level rejection on either call - apiOk/legacyOk stay
      // false, falling through to the failure branch below.
    }

    if (!apiOk || !legacyOk) {
      setLogoutError(true);
      return;
    }

    // Both logouts are confirmed - a full reload, not a targeted query
    // invalidation, is what actually clears every in-memory credential this
    // page holds: DevicesPage caches its own Bearer token with
    // staleTime: Infinity (useAuthToken()) and keeps its own
    // authFailed/preferCookieAuth state, neither of which this component can
    // reach into directly. Reloading re-fetches everything from a clean
    // slate instead of cross-invalidating a different component's cache.
    window.location.reload();
  };

  // Not yet known whether a session already exists - without this, a fast
  // settings failure racing a slower session check would flash the login
  // form even on an instance that turns out to already be authenticated.
  if (sessionQuery.isLoading) {
    return null;
  }

  if (settingsQuery.isError && sessionQuery.data?.authenticated !== true) {
    return (
      <main>
        {stringsQuery.data ? (
          <LoginForm strings={stringsQuery.data} onSuccess={() => settingsQuery.refetch()} />
        ) : stringsQuery.isError ? (
          // Deliberately not routed through str()/LoginForm's own strings -
          // this is the language fetch itself failing, so the normal
          // localization mechanism has nothing to offer. Without this, a
          // visitor stuck here after the language request exhausts its
          // retries would see "Loading..." forever with no way to reach
          // the sign-in form at all.
          <>
            <p>Could not load the sign-in page. Try again.</p>
            <button type="button" onClick={() => stringsQuery.refetch()}>Retry</button>
          </>
        ) : (
          <p>Loading...</p>
        )}
      </main>
    );
  }

  if (settingsQuery.isError) {
    // Already holds a valid session cookie, yet settings still failed - a
    // real backend problem, not an auth gate, so this does not point the
    // visitor back at sign-in.
    return (
      <main>
        <p>Could not load settings. Try reloading the page.</p>
      </main>
    );
  }

  if (!settingsQuery.data) {
    return null;
  }

  if (!settingsQuery.data.enableNewUi) {
    return (
      <main>
        <p>{str('NewUI_Disabled')}</p>
      </main>
    );
  }

  return (
    // AdminLTE's own `.content` class (app.css chain, loaded in index.html) -
    // its 15px padding is what Bootstrap's `.row` (Tiles.tsx's #TileCards)
    // expects to cancel its own -15px margins against; legacy always nests
    // `.row` inside `<section class="content">` for exactly this reason.
    // Without it, `.row`'s negative margins have nothing to compensate and
    // push the whole page 15px wider than the viewport.
    <main className="content">
      <ExperimentalBanner strings={stringsQuery.data} />
      <h1>{str('Device_Shortcut_Devices')}</h1>
      {sessionQuery.data?.authenticated === true && (
        // Only meaningful for a cookie session (the new login form) - a
        // visitor reaching this page via the Bearer/legacy-PHP-session path
        // never went through /api/auth/login, so there is nothing for this
        // button to sign out of.
        <>
          <button type="button" className="btn btn-danger newui-logout-button" onClick={handleLogout}>
            {str('About_Exit')}
          </button>
          {logoutError && <p role="alert">{str('Gen_SignOutFailed')}</p>}
        </>
      )}
      <DevicesPage />
    </main>
  );
}
