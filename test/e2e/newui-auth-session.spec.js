// Browser-level coverage for the cookie-session auth surface in newui/: the
// sign-in form a signed-out visitor now gets (instead of a dead end), the
// session re-check cadence (initial load + tab-visibility regain), and the
// custom CSRF header every /server/* call carries.
//
// A separate file rather than an addition to devices-table.spec.js: that
// file stays shared, byte-identical coverage across both the legacy jQuery
// adapter and this React one (the two-adapter rule) - this auth surface
// has no legacy-DataTables equivalent to share it with.
const { test, expect } = require('@playwright/test');
const { mockDevicesBackend, DEFAULT_SELECTED_KEYS, buildSettingsFixture } = require('./devices-fixtures');

const UI_CSRF_HEADER = 'x-netalertx-ui';

/**
 * Registers the mocks a signed-out page needs on a password-protected
 * instance: every PHP endpoint that `require_once`s security.php - both
 * query_json.php (settings) and app_config.php (the Bearer token) - serves
 * the same HTML redirect to an unauthenticated request, since they share
 * that one gate. Settings failing is exactly what makes `<App>` reach for
 * the session probe instead of the table, which is what this suite covers -
 * mocking settings as succeeding while the Bearer bridge fails is a
 * combination the real gate can never produce.
 */
async function mockSignedOut(page) {
  await page.route('**/php/server/query_json.php*', (route) => {
    route.fulfill({ status: 200, contentType: 'text/html', body: '<html>redirect to login</html>' });
  });
  await page.route('**/php/server/app_config.php*', (route) => {
    route.fulfill({ status: 200, contentType: 'text/html', body: '<html>redirect to login</html>' });
  });
}

test.describe('Signed-out visitor gets a real sign-in form', () => {
  test('the form renders with localized labels and issues no /server/graphql request', async ({ page }) => {
    const graphqlCalls = [];
    await mockSignedOut(page);
    await page.route('**/server/api/auth/session*', (route) => {
      route.fulfill({ json: { authenticated: false } });
    });
    await page.route('**/server/graphql', (route) => {
      graphqlCalls.push(route.request());
      route.fulfill({ json: { data: { devices: { devices: [], count: 0, dbCount: 0 } } } });
    });

    await page.goto('/newui/');
    await expect(page.locator('form.newui-login-form')).toBeVisible();
    // Resolved through useStrings() (en_us.json is plain static JSON, served
    // by nginx without any PHP session), not rendered as a raw key.
    await expect(page.locator('form.newui-login-form button[type="submit"]')).toHaveText('Log in');
    expect(graphqlCalls.length).toBe(0);
  });

  test('submitting the form posts credentials to the login endpoint with the CSRF header', async ({ page }) => {
    const loginRequests = [];
    await mockSignedOut(page);
    await page.route('**/server/api/auth/session*', (route) => {
      route.fulfill({ json: { authenticated: false } });
    });
    await page.route('**/server/api/auth/login', (route) => {
      loginRequests.push({
        method: route.request().method(),
        headers: route.request().headers(),
        body: route.request().postDataJSON(),
      });
      route.fulfill({ status: 401, json: { success: false, error: 'Invalid credentials' } });
    });

    await page.goto('/newui/');
    await page.locator('form.newui-login-form input[name="password"]').fill('wrong-password');
    await page.locator('form.newui-login-form button[type="submit"]').click();

    await expect(page.locator('form.newui-login-form [role="alert"]')).toHaveText('Incorrect username or password.');
    expect(loginRequests.length).toBe(1);
    expect(loginRequests[0].method).toBe('POST');
    expect(loginRequests[0].headers[UI_CSRF_HEADER]).toBe('1');
    expect(loginRequests[0].headers.authorization).toBeUndefined();
    expect(loginRequests[0].body).toEqual({ username: 'admin', password: 'wrong-password' });
  });

  test('a rate-limited login shows the lockout message, not a wrong-password message', async ({ page }) => {
    await mockSignedOut(page);
    await page.route('**/server/api/auth/session*', (route) => {
      route.fulfill({ json: { authenticated: false } });
    });
    await page.route('**/server/api/auth/login', (route) => {
      route.fulfill({ status: 429, json: { success: false, error: 'Too many failed attempts. Try again later.' } });
    });

    await page.goto('/newui/');
    await page.locator('form.newui-login-form button[type="submit"]').click();
    await expect(page.locator('form.newui-login-form [role="alert"]'))
      .toHaveText('Too many failed attempts. Try again later.');
  });

  test('a successful login re-probes the session, unblocks settings through the PHP bridge, and renders the table with no Bearer token', async ({ page }) => {
    let authenticated = false;
    const graphqlAuthHeaders = [];
    const settingsFixture = buildSettingsFixture({ selectedColumns: DEFAULT_SELECTED_KEYS });

    // query_json.php and app_config.php both sit behind the same
    // security.php gate - once the login below establishes a session,
    // security.php's cookie-check bridge makes both succeed together, so
    // both routes here key off the same flag rather than one being mocked
    // to already work (the exact combination the real gate can't produce).
    await page.route('**/php/server/query_json.php?file=table_settings.json*', (route) => {
      if (authenticated) {
        route.fulfill({ json: { data: settingsFixture } });
      } else {
        route.fulfill({ status: 200, contentType: 'text/html', body: '<html>redirect to login</html>' });
      }
    });
    await page.route('**/php/server/query_json.php?file=plugins.json*', (route) => {
      route.fulfill({ json: { data: [] } });
    });
    // Tiles/filters/online-history are read-only and unrelated to this
    // test's auth assertions, but DevicesPage fetches them unconditionally
    // once mounted - leaving them unmocked would let the request fall
    // through to the real backend.
    await page.route('**/php/server/query_json.php?file=table_devices_tiles.json*', (route) => {
      route.fulfill({ json: { data: [{ my_devices: 0 }] } });
    });
    await page.route('**/php/server/query_json.php?file=table_devices_filters.json*', (route) => {
      route.fulfill({ json: { data: [] } });
    });
    await page.route('**/php/server/query_json.php?file=table_online_history.json*', (route) => {
      route.fulfill({ json: { data: [] } });
    });
    // useScanEta's SSE connection starts the moment auth.ready flips true
    // (right after the login below) - without this mock, that fetch reaches
    // the real backend with no real session cookie (the login above is
    // entirely intercepted and never creates one), gets a genuine 401, and
    // the auth-failure handler correctly but unhelpfully bounces the page
    // straight back to the sign-in form.
    await page.route('**/sse/state*', (route) => {
      route.fulfill({ status: 200, contentType: 'text/event-stream', body: '' });
    });
    await page.route('**/php/server/app_config.php*', (route) => {
      if (authenticated) {
        route.fulfill({ json: { api_token: 'test-api-token', graphql_port: 20212 } });
      } else {
        route.fulfill({ status: 200, contentType: 'text/html', body: '<html>redirect to login</html>' });
      }
    });
    await page.route('**/server/api/auth/session*', (route) => {
      route.fulfill({ json: authenticated ? { authenticated: true, username: 'admin' } : { authenticated: false } });
    });
    await page.route('**/server/api/auth/login', (route) => {
      authenticated = true;
      route.fulfill({ json: { success: true, username: 'admin', provider: 'local' } });
    });
    await page.route('**/server/graphql', (route) => {
      const headers = route.request().headers();
      graphqlAuthHeaders.push({ auth: headers.authorization, csrf: headers[UI_CSRF_HEADER] });
      route.fulfill({ json: { data: { devices: { devices: [], count: 0, dbCount: 0 } } } });
    });

    await page.goto('/newui/');
    await expect(page.locator('form.newui-login-form')).toBeVisible();
    expect(graphqlAuthHeaders.length).toBe(0);

    await page.locator('form.newui-login-form input[name="password"]').fill('123456');
    await page.locator('form.newui-login-form button[type="submit"]').click();

    await expect(page.locator('table.dt-table')).toBeVisible({ timeout: 10000 });
    expect(graphqlAuthHeaders.length).toBeGreaterThan(0);
    graphqlAuthHeaders.forEach((h) => {
      expect(h.auth).toBeUndefined();
      expect(h.csrf).toBe('1');
    });
  });

  test('settings failing while a session cookie is already valid shows a backend-error message, not the sign-in form', async ({ page }) => {
    await page.route('**/php/server/query_json.php*', (route) => {
      route.fulfill({ status: 500, json: { error: 'Internal Server Error' } });
    });
    await page.route('**/server/api/auth/session*', (route) => {
      route.fulfill({ json: { authenticated: true, username: 'admin' } });
    });

    await page.goto('/newui/');
    await expect(page.locator('body')).toContainText('Could not load settings');
    await expect(page.locator('form.newui-login-form')).not.toBeVisible();
  });

  test('the language fetch itself failing shows an error with a retry, not "Loading..." forever', async ({ page }) => {
    // A signed-out visitor whose language fetch (en_us.json) exhausts
    // TanStack Query's own default retries must still get an escape hatch -
    // without it, App.tsx's `stringsQuery.data ? <LoginForm/> : <p>Loading...</p>`
    // branch has no third state and the sign-in form becomes unreachable.
    await mockSignedOut(page);
    await page.route('**/server/api/auth/session*', (route) => {
      route.fulfill({ json: { authenticated: false } });
    });
    await page.route('**/php/templates/language/en_us.json*', (route) => {
      route.fulfill({ status: 500, body: 'Internal Server Error' });
    });

    await page.goto('/newui/');
    // TanStack Query's default retry/backoff (3 retries, up to ~7s total)
    // has to actually exhaust before isError flips true - a generous
    // timeout, not a guess at React's own processing time.
    await expect(page.locator('body')).toContainText('Could not load the sign-in page', { timeout: 15000 });
    await expect(page.locator('form.newui-login-form')).not.toBeVisible();
    await expect(page.locator('button', { hasText: 'Retry' })).toBeVisible();
  });

  test('a cookie login after a stale-Bearer-token failure does not loop back to the sign-in form', async ({ page }) => {
    // useAuthToken() caches the Bearer token with staleTime: Infinity - a
    // cookie login succeeding later must not leave that stale value still
    // being sent, or is_authorized() (which checks Authorization first,
    // regardless of cookie validity) keeps rejecting it and bounces the
    // page straight back to the sign-in form every time, even though the
    // new cookie is perfectly valid on its own.
    const graphqlAuthHeaders = [];
    // Once tripped, stays tripped: the stale token is now permanently
    // rejected (e.g. API_TOKEN was regenerated), so the only way any
    // subsequent /server/graphql call can succeed is by no longer sending
    // it at all (the cookie path) - a fix that merely refetches the same
    // still-cached token, or resends it unconditionally, keeps failing here
    // exactly as it would against the real backend.
    let staleTokenNowRejected = false;
    await mockDevicesBackend(page, { selectedColumns: DEFAULT_SELECTED_KEYS });
    await page.route('**/server/graphql', (route) => {
      const headers = route.request().headers();
      graphqlAuthHeaders.push(headers.authorization);
      if (staleTokenNowRejected && headers.authorization === 'Bearer test-api-token') {
        route.fulfill({ status: 403, body: 'Forbidden' });
        return;
      }
      route.fulfill({ json: { data: { devices: { devices: [], count: 0, dbCount: 0 } } } });
    });
    let cookieAuthenticated = false;
    await page.route('**/server/api/auth/session*', (route) => {
      route.fulfill({ json: { authenticated: cookieAuthenticated } });
    });
    await page.route('**/server/api/auth/login', (route) => {
      cookieAuthenticated = true;
      route.fulfill({ json: { success: true, username: 'admin', provider: 'local' } });
    });

    await page.goto('/newui/');
    await page.waitForSelector('table.dt-table', { timeout: 20000 });
    expect(graphqlAuthHeaders[0]).toBe('Bearer test-api-token');

    staleTokenNowRejected = true;
    await page.locator('input[type="search"]').fill('trigger-a-refetch');
    await expect(page.locator('form.newui-login-form')).toBeVisible({ timeout: 10000 });

    await page.locator('form.newui-login-form input[name="password"]').fill('123456');
    await page.locator('form.newui-login-form button[type="submit"]').click();

    await expect(page.locator('table.dt-table')).toBeVisible({ timeout: 10000 });
    await expect(page.locator('form.newui-login-form')).not.toBeVisible();
    const headersAfterLogin = graphqlAuthHeaders.slice(
      graphqlAuthHeaders.lastIndexOf('Bearer test-api-token') + 1,
    );
    expect(headersAfterLogin.length).toBeGreaterThan(0);
    headersAfterLogin.forEach((auth) => expect(auth).toBeUndefined());
  });

  test('a successful login still authenticates the page even when the immediate session refetch afterward fails', async ({ page }) => {
    // LoginForm's onSuccess() runs right after POSTing to /api/auth/login
    // and invalidating the session query - that invalidation triggers its
    // own refetch to /api/auth/session. If *that* request fails (a
    // transient blip, unrelated to whether the login itself succeeded),
    // the fix under test must not leave the page believing authenticated
    // is still false: the login response itself is what should have
    // settled it, not a second network round trip.
    // Flag-based, not a raw call count: the page can legitimately probe
    // /api/auth/session more than once before login even happens (observed
    // live - two calls land during initial mount alone), so counting to a
    // fixed number and failing "whichever one happens to be #2" doesn't
    // reliably target the one call this test actually cares about. Only the
    // *first* session check after a successful login is made to fail;
    // anything before login (always false) or after that one failure
    // (true, reflecting the real state) behaves normally.
    let staleTokenNowRejected = false;
    let loginSucceeded = false;
    let failedThePostLoginRefetchOnce = false;
    await mockDevicesBackend(page, { selectedColumns: DEFAULT_SELECTED_KEYS });
    await page.route('**/server/graphql', (route) => {
      const headers = route.request().headers();
      if (staleTokenNowRejected && headers.authorization === 'Bearer test-api-token') {
        route.fulfill({ status: 403, body: 'Forbidden' });
        return;
      }
      route.fulfill({ json: { data: { devices: { devices: [], count: 0, dbCount: 0 } } } });
    });
    await page.route('**/server/api/auth/session*', (route) => {
      if (loginSucceeded && !failedThePostLoginRefetchOnce) {
        // The call right after login's own invalidateQueries() - the exact
        // one this fix must not depend on succeeding.
        failedThePostLoginRefetchOnce = true;
        route.fulfill({ status: 500, body: 'Internal Server Error' });
        return;
      }
      route.fulfill({ json: { authenticated: loginSucceeded } });
    });
    await page.route('**/server/api/auth/login', (route) => {
      loginSucceeded = true;
      route.fulfill({ json: { success: true, username: 'admin', provider: 'local' } });
    });

    await page.goto('/newui/');
    await page.waitForSelector('table.dt-table', { timeout: 20000 });

    staleTokenNowRejected = true;
    await page.locator('input[type="search"]').fill('trigger-a-refetch');
    await expect(page.locator('form.newui-login-form')).toBeVisible({ timeout: 10000 });

    await page.locator('form.newui-login-form input[name="password"]').fill('123456');
    await page.locator('form.newui-login-form button[type="submit"]').click();

    await expect(page.locator('table.dt-table')).toBeVisible({ timeout: 10000 });
    await expect(page.locator('form.newui-login-form')).not.toBeVisible();
  });
});

test.describe('Session re-check cadence', () => {
  test('the session is probed on load and again when the tab regains visibility', async ({ page }) => {
    let probes = 0;
    await mockDevicesBackend(page, { selectedColumns: DEFAULT_SELECTED_KEYS });
    await page.route('**/server/api/auth/session*', (route) => {
      probes += 1;
      route.fulfill({ json: { authenticated: true, username: 'admin' } });
    });

    await page.goto('/newui/');
    await page.waitForSelector('table.dt-table', { timeout: 20000 });
    const afterLoad = probes;
    expect(afterLoad).toBeGreaterThan(0);

    // document.visibilityState is read-only, so the real hidden->visible
    // sequence is simulated by overriding the getter and dispatching the
    // same event the browser would.
    await page.evaluate(() => {
      Object.defineProperty(document, 'visibilityState', { configurable: true, get: () => 'hidden' });
      document.dispatchEvent(new Event('visibilitychange'));
      Object.defineProperty(document, 'visibilityState', { configurable: true, get: () => 'visible' });
      document.dispatchEvent(new Event('visibilitychange'));
    });

    await expect.poll(() => probes, { timeout: 5000 }).toBeGreaterThan(afterLoad);
  });
});

test.describe('CSRF header on the Bearer path', () => {
  test('every /server/graphql request carries the header even when a Bearer token is present', async ({ page }) => {
    const seen = [];
    await mockDevicesBackend(page, { selectedColumns: DEFAULT_SELECTED_KEYS });
    await page.route('**/server/graphql', (route) => {
      const headers = route.request().headers();
      seen.push({ auth: headers.authorization, csrf: headers[UI_CSRF_HEADER] });
      route.fulfill({ json: { data: { devices: { devices: [], count: 0, dbCount: 0 } } } });
    });

    await page.goto('/newui/');
    await page.waitForSelector('table.dt-table', { timeout: 20000 });

    expect(seen.length).toBeGreaterThan(0);
    seen.forEach((h) => {
      expect(h.auth).toBe('Bearer test-api-token');
      expect(h.csrf).toBe('1');
    });
  });
});

test.describe('Logout', () => {
  test('a cookie-authenticated visitor sees a sign-out button; clicking it clears the session', async ({ page }) => {
    // mockDevicesBackend's own app_config.php mock always supplies a Bearer
    // token, independent of the session cookie - matching real behaviour
    // (a machine/Bearer caller is never affected by cookie state), so
    // logging out here cannot be asserted by watching the devices table
    // disappear. What logout actually owns is the session-cookie signal
    // itself - asserted directly via the button's own visibility condition
    // (sessionQuery.data.authenticated), which is exactly what flips.
    let authenticated = true;
    let logoutCalls = 0;
    let legacyLogoutCalls = 0;
    await mockDevicesBackend(page, { selectedColumns: DEFAULT_SELECTED_KEYS });
    await page.route('**/server/api/auth/session*', (route) => {
      route.fulfill({ json: authenticated ? { success: true, authenticated: true, username: 'admin' } : { success: true, authenticated: false } });
    });
    await page.route('**/server/api/auth/logout', (route) => {
      logoutCalls += 1;
      authenticated = false;
      route.fulfill({ json: { success: true, message: 'Signed out' } });
    });
    // security.php's cookie bridge can establish a separate PHP session
    // ($_SESSION['login'] = 1) that /api/auth/logout alone has no way to
    // end - signing out of the new UI must also hit the legacy logout
    // action, or that PHP session (and the bridge re-establishing it from
    // a cookie that, in this mock, is still technically unexpired) outlives
    // the new UI's own sign-out.
    await page.route('**/index.php?action=logout', (route) => {
      legacyLogoutCalls += 1;
      route.fulfill({ status: 302, headers: { Location: 'index.php' } });
    });

    await page.goto('/newui/');
    await page.waitForSelector('table.dt-table', { timeout: 20000 });
    const logoutButton = page.locator('button.newui-logout-button');
    await expect(logoutButton).toBeVisible();

    await logoutButton.click();
    expect(logoutCalls).toBe(1);
    expect(legacyLogoutCalls).toBe(1);
    await expect(logoutButton).not.toBeVisible();
  });

  test('a Bearer-only (non-cookie) session shows no sign-out button', async ({ page }) => {
    // mockDevicesBackend doesn't mock /server/api/auth/session - the real
    // backend answers it directly, and with no real cookie on this request
    // reports authenticated: false, which is exactly the Bearer-only shape
    // this test wants (no cookie session to sign out of).
    await mockDevicesBackend(page, { selectedColumns: DEFAULT_SELECTED_KEYS });

    await page.goto('/newui/');
    await page.waitForSelector('table.dt-table', { timeout: 20000 });
    await expect(page.locator('button.newui-logout-button')).not.toBeVisible();
  });

  test('a confirmed sign-out discards the cached Bearer token - reloading lands on the sign-in form, not a stale table', async ({ page }) => {
    // app_config.php (the Bearer-token source) and the settings fetch are
    // both gated by the same `authenticated` flag the logout handlers below
    // flip - unlike mockDevicesBackend's own app_config.php mock, which
    // always supplies a token regardless of session state and so can never
    // prove the token was actually discarded. Real security.php gates both
    // of these PHP endpoints behind the exact same $_SESSION['login'] check
    // that session_destroy() + clearing both cookies tears down, so this
    // mirrors what a real logout does to both endpoints at once.
    let authenticated = true;
    let logoutCalls = 0;
    let legacyLogoutCalls = 0;
    const settingsFixture = buildSettingsFixture({ selectedColumns: DEFAULT_SELECTED_KEYS });

    await page.route('**/php/server/query_json.php?file=table_settings.json*', (route) => {
      if (authenticated) {
        route.fulfill({ json: { data: settingsFixture } });
      } else {
        route.fulfill({ status: 200, contentType: 'text/html', body: '<html>redirect to login</html>' });
      }
    });
    await page.route('**/php/server/query_json.php?file=plugins.json*', (route) => {
      route.fulfill({ json: { data: [] } });
    });
    await page.route('**/php/server/query_json.php?file=table_devices_tiles.json*', (route) => {
      route.fulfill({ json: { data: [{ my_devices: 0 }] } });
    });
    await page.route('**/php/server/query_json.php?file=table_devices_filters.json*', (route) => {
      route.fulfill({ json: { data: [] } });
    });
    await page.route('**/php/server/query_json.php?file=table_online_history.json*', (route) => {
      route.fulfill({ json: { data: [] } });
    });
    await page.route('**/sse/state*', (route) => {
      route.fulfill({ status: 200, contentType: 'text/event-stream', body: '' });
    });
    await page.route('**/php/server/app_config.php*', (route) => {
      if (authenticated) {
        route.fulfill({ json: { api_token: 'test-api-token', graphql_port: 20212 } });
      } else {
        route.fulfill({ status: 200, contentType: 'text/html', body: '<html>redirect to login</html>' });
      }
    });
    await page.route('**/server/api/auth/session*', (route) => {
      route.fulfill({ json: authenticated ? { success: true, authenticated: true, username: 'admin' } : { success: true, authenticated: false } });
    });
    await page.route('**/server/api/auth/logout', (route) => {
      logoutCalls += 1;
      authenticated = false;
      route.fulfill({ json: { success: true, message: 'Signed out' } });
    });
    await page.route('**/index.php?action=logout', (route) => {
      legacyLogoutCalls += 1;
      route.fulfill({ status: 302, headers: { Location: 'index.php' } });
    });
    await page.route('**/server/graphql', (route) => {
      route.fulfill({ json: { data: { devices: { devices: [], count: 0, dbCount: 0 } } } });
    });

    await page.goto('/newui/');
    await page.waitForSelector('table.dt-table', { timeout: 20000 });
    const logoutButton = page.locator('button.newui-logout-button');
    await expect(logoutButton).toBeVisible();

    await logoutButton.click();

    expect(logoutCalls).toBe(1);
    expect(legacyLogoutCalls).toBe(1);
    // The reload re-fetches app_config.php, now gated by the same flag the
    // logout handlers above flipped - a cached-but-stale Bearer token from
    // before logout cannot be what still authorizes the page.
    await expect(page.locator('form.newui-login-form')).toBeVisible({ timeout: 10000 });
  });

  test('a failed sign-out shows an error, keeps the button usable, and does not reload or discard the session', async ({ page }) => {
    await mockDevicesBackend(page, { selectedColumns: DEFAULT_SELECTED_KEYS });
    await page.route('**/server/api/auth/session*', (route) => {
      route.fulfill({ json: { success: true, authenticated: true, username: 'admin' } });
    });
    await page.route('**/server/api/auth/logout', (route) => {
      route.fulfill({ status: 500, json: { success: false, error: 'Internal Server Error' } });
    });
    await page.route('**/index.php?action=logout', (route) => {
      route.fulfill({ status: 302, headers: { Location: 'index.php' } });
    });

    await page.goto('/newui/');
    await page.waitForSelector('table.dt-table', { timeout: 20000 });
    const logoutButton = page.locator('button.newui-logout-button');
    await expect(logoutButton).toBeVisible();
    await page.evaluate(() => { window.__noReloadMarker = true; });

    await logoutButton.click();

    await expect(page.locator('[role="alert"]')).toHaveText('Sign out failed. Try again.');
    // Still visible and clickable - a failed sign-out must not strand the
    // visitor with no way to retry.
    await expect(logoutButton).toBeVisible();
    await expect(page.locator('table.dt-table')).toBeVisible();
    // No reload happened on failure - the marker would not survive one.
    expect(await page.evaluate(() => window.__noReloadMarker)).toBe(true);
  });
});
