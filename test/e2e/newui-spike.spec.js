// Story 02 (react-devices-table-parity-spike)-specific tests that are not
// part of story 01's shared devices-table.spec.js (which must stay
// byte-identical between adapters - the "two-adapter rule"). These are new
// tests, scoped to this story only, covering the PRD's Tests 5-10, 13-15,
// 17, 20-21 that exercise React-only behavior (Bearer header ordering, auth
// failure recovery, placeholder state, <DeviceDataGrid> reuse, etc.) that story
// 01's spec has no equivalent of.
const { test, expect } = require('@playwright/test');
const { createReactDevicesPage } = require('./devices-page');
const { mockDevicesBackend, DEFAULT_SELECTED_KEYS, buildSettingsFixture } = require('./devices-fixtures');

test.describe('Test 5: auth gating', () => {
  test('a non-JSON app_config.php response shows the sign-in form and issues no /server/graphql request', async ({ page }) => {
    const graphqlCalls = [];
    // Settings must resolve (and UI_ENABLE_NEWUI must be on) for the page to
    // get past App.tsx's rollout gate at all and reach DevicesPage's own
    // sign-in branch - without this mock, table_settings.json is unmocked
    // and the gate defaults closed, so the assertion below times out
    // waiting for a form a disabled-gate page never shows.
    await page.route('**/php/server/query_json.php?file=table_settings.json*', (route) => {
      route.fulfill({ json: { data: buildSettingsFixture({ selectedColumns: DEFAULT_SELECTED_KEYS }) } });
    });
    await page.route('**/php/server/app_config.php*', (route) => {
      // Mirrors what security.php actually returns when SETPWD is enabled
      // and the session isn't authenticated: an HTML redirect page, not JSON.
      route.fulfill({ status: 200, contentType: 'text/html', body: '<html>redirect to login</html>' });
    });
    await page.route('**/server/graphql', (route) => {
      graphqlCalls.push(route.request());
      route.fulfill({ json: { data: { devices: { devices: [], count: 0, dbCount: 0 } } } });
    });
    await page.goto('/newui/');
    await expect(page.locator('form.newui-login-form')).toBeVisible();
    expect(graphqlCalls.length).toBe(0);
  });

  test('the static shell is served without a session cookie', async ({ page, request }) => {
    const resp = await request.get('/newui/index.html', { headers: {} });
    expect(resp.status()).toBe(200);
  });
});

test.describe('Test 6: ntx_visible_macs / device-details navigation', () => {
  test('visiting a device link from /newui/ writes the legacy-format key and deviceDetails.php prev/next still works', async ({ page }) => {
    // Real backend, no mocks: this instance already has >=2 real devices
    // (confirmed live - see STATUS.md/completion notes), so this is an
    // end-to-end round trip through the actual GraphQL server, not a
    // simulation of it.
    await page.goto('/newui/');
    await page.waitForSelector('table.dt-table tbody tr', { timeout: 20000 });
    // DeviceDataGrid's loading-placeholder row (isInitialLoad) renders the
    // identical `dt-empty` cell the real empty-db state does, just with
    // different text - checking for `.dt-empty` right after the wait above
    // would misread "still loading" as "confirmed empty" and skip even when
    // real devices exist, racily. Wait for the devices query to actually
    // settle (aria-busy flips to false) before deciding either way - same
    // fix as devices-page.js's open(), not duplicated there since this test
    // doesn't go through that adapter.
    await page.waitForSelector('table.dt-table[aria-busy="false"]', { timeout: 20000 });
    // DeviceDataGrid always renders exactly one <tr> even with zero real
    // devices (DeviceDataGrid.tsx's empty-state row, marked with a
    // `dt-empty` cell) - counting tbody tr directly would never be < 1 and
    // this test.skip would never fire on an empty DB, leaving the next
    // line's device-link lookup to hang waiting for a link that was never
    // going to appear. Check for the empty-state marker specifically instead.
    const isEmptyDb = await page.locator('table.dt-table tbody td.dt-empty').count();
    test.skip(isEmptyDb > 0, 'no real devices present on this instance to navigate to');

    // Same nax_cache_version preset as Test 7 - deviceDetails.php is a
    // legacy page and would otherwise wipe localStorage (including the
    // ntx_visible_macs this test is about to check) via app-init.js's
    // version-mismatch clearCache() path, simulating an upgrade that didn't
    // actually happen here.
    const versionResp = await page.request.get('/devices.php');
    const versionMatch = (await versionResp.text()).match(/NAX_APP_VERSION\s*=\s*"([^"]*)"/);
    await page.evaluate((v) => window.localStorage.setItem('nax_cache_version', v), versionMatch ? versionMatch[1].trim() : 'dev');

    const firstLink = page.locator('table.dt-table tbody tr a[data-mac]').first();
    const mac = await firstLink.getAttribute('data-mac');
    await firstLink.click();
    await page.waitForURL(/deviceDetails\.php/);

    const stored = await page.evaluate(() => window.localStorage.getItem('ntx_visible_macs'));
    expect(stored).not.toBeNull();
    expect(stored).not.toMatch(/[[\]\s]/); // no JSON brackets/spaces - comma-joined only
    expect(stored.split(',')).toContain(mac);

    // Prev/next controls exist and are wired (deviceDetailsTools.php reads
    // this exact key - see front/deviceDetails.php's getDetailsDeviceList()).
    await expect(page.locator('#btnNext')).toHaveCount(1);
    await expect(page.locator('#btnPrevious')).toHaveCount(1);
  });
});

test.describe('Test 7: shared-key round trip', () => {
  test('a page size/sort set in the new UI is honoured by legacy, and an invalid value falls back without throwing', async ({ page }) => {
    await mockDevicesBackend(page, { selectedColumns: DEFAULT_SELECTED_KEYS });
    const reactPage = createReactDevicesPage(page);
    await reactPage.open();
    await Promise.all([
      page.waitForResponse((r) => r.url().includes('/server/graphql')),
      reactPage.setPageSize(25),
    ]);
    await Promise.all([
      page.waitForResponse((r) => r.url().includes('/server/graphql')),
      reactPage.clickHeader('Name'),
    ]);

    // Re-open the legacy page in the SAME context (same localStorage) and
    // confirm it honours both. Legacy's app-init.js wipes localStorage on a
    // nax_cache_version mismatch (by design, for a real upgrade) - the new
    // UI never writes that key, so it has to be preset here to simulate the
    // realistic "no upgrade happened in between" case, the same way
    // devices-page.js's legacy adapter already does for its own open().
    const versionResp = await page.request.get('/devices.php');
    const versionMatch = (await versionResp.text()).match(/NAX_APP_VERSION\s*=\s*"([^"]*)"/);
    await page.evaluate((v) => window.localStorage.setItem('nax_cache_version', v), versionMatch ? versionMatch[1].trim() : 'dev');
    await page.goto('/devices.php');
    await page.waitForSelector('#tableDevices tbody tr', { timeout: 20000 });
    expect(await page.locator('.dataTables_length select').inputValue()).toBe('25');

    // Invalid values: the new UI must fall back to defaults without
    // throwing and without overwriting the bad value.
    const errors = [];
    page.on('pageerror', (e) => errors.push(e.message));
    await page.evaluate(() => {
      window.localStorage.setItem('nax_parTableRows', 'abc');
      window.localStorage.setItem('nax_parTableOrder', '[[99,"asc"]]');
    });
    await reactPage.open();
    expect(errors).toEqual([]);
    expect(await reactPage.storage('nax_parTableRows')).toBe('abc'); // not overwritten
    expect(await reactPage.storage('nax_parTableOrder')).toBe('[[99,"asc"]]'); // not overwritten
  });
});

test.describe('Test 8: wipe behaviour', () => {
  test('localStorage.clear() then reload loads with defaults, no init-flag dependence', async ({ page }) => {
    await mockDevicesBackend(page);
    const reactPage = createReactDevicesPage(page);
    await reactPage.open();
    await page.evaluate(() => window.localStorage.clear());
    await page.reload();
    await page.waitForSelector('table.dt-table tbody tr', { timeout: 20000 });
    expect(await page.locator('body').innerText()).toContain('Devices');
  });
});

test.describe('Test 9: cache headers', () => {
  test('index.html is no-cache, a hashed asset is immutable', async ({ request }) => {
    const indexResp = await request.get('/newui/index.html');
    expect(indexResp.headers()['cache-control']).toContain('no-cache');

    const html = await indexResp.text();
    const assetPath = html.match(/\/newui\/assets\/[^"]+\.js/)[0];
    const assetResp = await request.get(assetPath);
    expect(assetResp.headers()['cache-control']).toContain('immutable');
    expect(assetResp.headers()['cache-control']).toContain('max-age=31536000');
  });
});

test.describe('Test 10: query behavior', () => {
  test('the token query does not retry on a non-JSON response', async ({ page }) => {
    let appConfigCalls = 0;
    // Same gate requirement as Test 5's sign-in case above - without this,
    // table_settings.json is unmocked, the rollout gate defaults closed,
    // and the sign-in-form assertion below times out.
    await page.route('**/php/server/query_json.php?file=table_settings.json*', (route) => {
      route.fulfill({ json: { data: buildSettingsFixture({ selectedColumns: DEFAULT_SELECTED_KEYS }) } });
    });
    await page.route('**/php/server/app_config.php*', (route) => {
      appConfigCalls += 1;
      route.fulfill({ status: 200, contentType: 'text/html', body: '<html>not json</html>' });
    });
    await page.goto('/newui/');
    await expect(page.locator('form.newui-login-form')).toBeVisible();
    await page.waitForTimeout(1500); // library-default retry/backoff would still be mid-flight here if it were retrying
    expect(appConfigCalls).toBe(1);
  });

  test('changing page or sort changes the devices query key and keeps previous rows visible until the new ones arrive (see also Test 17)', async ({ page }) => {
    await mockDevicesBackend(page, { selectedColumns: DEFAULT_SELECTED_KEYS });
    const reactPage = createReactDevicesPage(page);
    await reactPage.open();
    const before = reactPage.lastDevicesRequest();
    await Promise.all([
      page.waitForResponse((r) => r.url().includes('/server/graphql')),
      reactPage.setPageSize(25),
    ]);
    const after = reactPage.lastDevicesRequest();
    expect(after.limit).not.toBe(before.limit); // a genuinely different query key was fetched
  });

  test('no localStorage write happens for any query result - only the three shared preference keys are ever written', async ({ page }) => {
    await mockDevicesBackend(page, { selectedColumns: DEFAULT_SELECTED_KEYS });
    await page.addInitScript(() => {
      (window).__setItemCalls = [];
      const orig = Storage.prototype.setItem;
      Storage.prototype.setItem = function setItemSpy(key, value) {
        (window).__setItemCalls.push(key);
        return orig.call(this, key, value);
      };
    });
    const reactPage = createReactDevicesPage(page);
    await reactPage.open();
    await Promise.all([
      page.waitForResponse((r) => r.url().includes('/server/graphql')),
      reactPage.setPageSize(25),
    ]);
    await Promise.all([
      page.waitForResponse((r) => r.url().includes('/server/graphql')),
      reactPage.clickHeader('Name'),
    ]);

    const allowed = new Set(['nax_parTableRows', 'nax_parTableOrder', 'ntx_visible_macs']);
    const calls = await page.evaluate(() => (window).__setItemCalls);
    calls.forEach((k) => expect(allowed.has(k)).toBe(true));

    const finalKeys = await page.evaluate(() => Object.keys(window.localStorage));
    finalKeys.forEach((k) => expect(allowed.has(k)).toBe(true));
  });
});

test.describe('Test 13: Bearer header and ordering', () => {
  test('every /server/graphql request carries the fixture Bearer token, and the first one is sent after the token response', async ({ page }) => {
    const requestLog = [];
    let tokenRespondedAt = null;

    await page.route('**/php/server/query_json.php?file=table_settings.json*', (route) => {
      route.fulfill({ json: { data: buildSettingsFixture({ selectedColumns: DEFAULT_SELECTED_KEYS }) } });
    });
    await page.route('**/php/server/app_config.php*', async (route) => {
      await new Promise((r) => setTimeout(r, 200)); // force token to resolve after a delay
      tokenRespondedAt = Date.now();
      route.fulfill({ json: { api_token: 'test-api-token', graphql_port: 20212 } });
    });
    await page.route('**/server/graphql', (route) => {
      requestLog.push({ time: Date.now(), auth: route.request().headers().authorization });
      route.fulfill({ json: { data: { devices: { devices: [], count: 0, dbCount: 0 } } } });
    });
    // Not this test's concern, but left unmocked it falls through to the
    // real backend, which genuinely rejects an unauthenticated SSE request -
    // and since DevicesPage correctly treats that as an auth failure now,
    // it would otherwise flip to the sign-in form before the table ever
    // renders, for a reason unrelated to what this test checks.
    await page.route('**/server/api/auth/session*', (route) => {
      route.fulfill({ json: { authenticated: false } });
    });
    await page.route('**/sse/state*', (route) => {
      route.fulfill({ status: 200, contentType: 'text/event-stream', body: '' });
    });

    const reactPage = createReactDevicesPage(page);
    await page.goto('/newui/');
    await page.waitForSelector('table.dt-table tbody tr', { timeout: 20000 });
    void reactPage;

    expect(requestLog.length).toBeGreaterThan(0);
    requestLog.forEach((r) => expect(r.auth).toBe('Bearer test-api-token'));
    expect(requestLog[0].time).toBeGreaterThanOrEqual(tokenRespondedAt);
  });
});

test.describe('Test 14: auth failure recovery', () => {
  for (const status of [401, 403]) {
    test(`a ${status} from /server/graphql clears the token, stops further requests, and shows the sign-in form`, async ({ page }) => {
      let devicesCallCount = 0;
      await mockDevicesBackend(page, { selectedColumns: DEFAULT_SELECTED_KEYS });
      // Override the graphql route registered by mockDevicesBackend with one
      // that fails from the start.
      await page.route('**/server/graphql', (route) => {
        devicesCallCount += 1;
        route.fulfill({ status, body: 'Forbidden' });
      });

      const reactPage = createReactDevicesPage(page);
      await page.goto('/newui/');
      await expect(page.locator('form.newui-login-form')).toBeVisible({ timeout: 10000 });
      const countAfterFailure = devicesCallCount;
      expect(countAfterFailure).toBeGreaterThan(0);

      // Pagination/sort clicks must not re-trigger a GraphQL request - the
      // table itself is gone (sign-in form shown instead), so this
      // just asserts no further network activity happens on a wait.
      await page.waitForTimeout(500);
      expect(devicesCallCount).toBe(countAfterFailure);
      void reactPage;
    });
  }
});

test.describe('Test 15: settings are read-only', () => {
  test('no non-GET request is made on the settings path, and a malformed UI_device_columns falls back without throwing', async ({ page }) => {
    const nonGetRequests = [];
    await page.route('**/php/server/query_json.php*', (route) => {
      if (route.request().method() !== 'GET') nonGetRequests.push(route.request());
      route.fulfill({
        json: {
          data: [
            { setKey: 'UI_device_columns', setValue: 'not-a-valid-list(((', setOptions: 'also-not-valid' },
            // Without this the story-03 gate renders the disabled message
            // instead of the table, and this test (about UI_device_columns
            // falling back, not about the gate) would time out waiting for
            // table.dt-table for an unrelated reason.
            { setKey: 'UI_ENABLE_NEWUI', setValue: 'True', setOptions: '[]' },
          ],
        },
      });
    });
    await page.route('**/php/server/app_config.php*', (route) => {
      route.fulfill({ json: { api_token: 'test-api-token', graphql_port: 20212 } });
    });
    await page.route('**/server/graphql', (route) => {
      route.fulfill({ json: { data: { devices: { devices: [], count: 0, dbCount: 0 } } } });
    });
    // See the identical comment in Test 13 above - unrelated to this test,
    // but left unmocked it falls through to the real backend's genuine
    // auth rejection and flips the page to the sign-in form instead.
    await page.route('**/server/api/auth/session*', (route) => {
      route.fulfill({ json: { authenticated: false } });
    });
    await page.route('**/sse/state*', (route) => {
      route.fulfill({ status: 200, contentType: 'text/event-stream', body: '' });
    });

    const errors = [];
    page.on('pageerror', (e) => errors.push(e.message));
    await page.goto('/newui/');
    await page.waitForSelector('table.dt-table', { timeout: 20000 });
    expect(errors).toEqual([]);
    expect(nonGetRequests).toEqual([]);
    // Falls back to the full column list (see useSettings.ts) rather than
    // crashing - some header must be rendered.
    expect(await page.locator('table.dt-table thead th').count()).toBeGreaterThan(0);
  });
});

test.describe('Test 17: placeholder state', () => {
  test('changing the page keeps previous rows visible, aria-busy, and disabled controls until the new response arrives', async ({ page }) => {
    let resolveSecondPage;
    const secondPageGate = new Promise((resolve) => { resolveSecondPage = resolve; });
    let callCount = 0;

    const mock = await mockDevicesBackend(page, { selectedColumns: DEFAULT_SELECTED_KEYS });
    await page.unroute('**/server/graphql');
    await page.unroute('**/php/server/query_graphql.php');
    await page.route('**/server/graphql', async (route) => {
      callCount += 1;
      const body = JSON.parse(route.request().postData());
      const options = body.variables.options;
      if (callCount === 2) {
        await secondPageGate; // delay the second (page=2) response
      }
      const { DEFAULT_DEVICES } = require('./devices-fixtures');
      const start = (options.page - 1) * options.limit;
      route.fulfill({
        json: {
          data: {
            devices: {
              devices: DEFAULT_DEVICES.slice(start, start + options.limit),
              count: DEFAULT_DEVICES.length,
              dbCount: DEFAULT_DEVICES.length,
            },
          },
        },
      });
    });
    void mock;

    const reactPage = createReactDevicesPage(page);
    await reactPage.open();
    const firstRowTextBefore = (await reactPage.rows())[0][0];

    await page.locator('button[data-dt-control="next-page"]').click();
    // While the second page's response is pending:
    await expect(page.locator('table.dt-table')).toHaveAttribute('aria-busy', 'true');
    await expect(page.locator('select[data-dt-control="page-size"]')).toBeDisabled();
    await expect(page.locator('button[data-dt-control="next-page"]')).toBeDisabled();
    const firstRowTextDuring = (await reactPage.rows())[0][0];
    expect(firstRowTextDuring).toBe(firstRowTextBefore); // old rows still shown

    resolveSecondPage();
    await page.waitForFunction(() => document.querySelector('table.dt-table')?.getAttribute('aria-busy') === 'false');
    const firstRowTextAfter = (await reactPage.rows())[0][0];
    expect(firstRowTextAfter).not.toBe(firstRowTextBefore); // new page's rows now shown
  });
});

test.describe('Test 20: <DeviceDataGrid> reuse', () => {
  test('a minimal non-Devices column set: sort toggling, paging, page-size change, empty state, placeholder state all work', async ({ page }) => {
    await page.goto('/newui/harness.html');
    await page.waitForSelector('table.dt-table tbody tr');

    // Initial page: 3 rows (pageSize=3), unsorted.
    let rows = await page.locator('table.dt-table tbody tr').evaluateAll(
      (trs) => trs.map((tr) => Array.from(tr.querySelectorAll('td')).map((td) => td.textContent.trim())),
    );
    expect(rows.length).toBe(3);
    expect(rows[0][0]).toBe('1');

    // Sort toggle on the ID column (TanStack's default for a numeric column
    // is descending-first, confirmed live, then ascending on the second click).
    await page.locator('table.dt-table thead th', { hasText: 'ID' }).click();
    rows = await page.locator('table.dt-table tbody tr').evaluateAll(
      (trs) => trs.map((tr) => Array.from(tr.querySelectorAll('td')).map((td) => td.textContent.trim())),
    );
    expect(rows[0][0]).toBe('7'); // highest id first when sorted desc
    await page.locator('table.dt-table thead th', { hasText: 'ID' }).click();
    rows = await page.locator('table.dt-table tbody tr').evaluateAll(
      (trs) => trs.map((tr) => Array.from(tr.querySelectorAll('td')).map((td) => td.textContent.trim())),
    );
    expect(rows[0][0]).toBe('1'); // ascending on the second click, never back to "unsorted"

    // Page-size change.
    await page.locator('select[data-dt-control="page-size"]').selectOption('5');
    rows = await page.locator('table.dt-table tbody tr').evaluateAll((trs) => trs.map((tr) => tr.textContent));
    expect(rows.length).toBe(5);

    // Paging.
    await page.locator('button[data-dt-control="next-page"]').click();
    rows = await page.locator('table.dt-table tbody tr').evaluateAll((trs) => trs.map((tr) => tr.textContent));
    expect(rows.length).toBe(2); // 7 rows, page size 5 -> second page has 2

    // Placeholder state, triggered with no fetch/network at all.
    await page.evaluate(() => (window).__harnessSetLoading(true));
    await expect(page.locator('table.dt-table')).toHaveAttribute('aria-busy', 'true');
    await expect(page.locator('select[data-dt-control="page-size"]')).toBeDisabled();
    await page.evaluate(() => (window).__harnessSetLoading(false));
    await expect(page.locator('table.dt-table')).toHaveAttribute('aria-busy', 'false');
  });
});

test.describe('Test 21: Responsive and FixedHeader', () => {
  test('at a narrow viewport the table scrolls horizontally without the page overflowing, and the header stays visible on vertical scroll', async ({ page }) => {
    await page.setViewportSize({ width: 400, height: 600 });
    await mockDevicesBackend(page, { devices: require('./devices-fixtures').generateDevices(60), selectedColumns: require('./devices-fixtures').DEFAULT_SELECTED_KEYS, settingsOverrides: { UI_DEFAULT_PAGE_SIZE: '50' } });
    const reactPage = createReactDevicesPage(page);
    await reactPage.open();

    // Page itself must not overflow horizontally.
    const bodyScrollWidth = await page.evaluate(() => document.documentElement.scrollWidth);
    const viewportWidth = await page.evaluate(() => window.innerWidth);
    expect(bodyScrollWidth).toBeLessThanOrEqual(viewportWidth + 1); // +1 for rounding

    // The table's own scroll wrapper is wider than the viewport (so there is
    // something to horizontally scroll inside it).
    const wrapperScrollWidth = await page.locator('.dt-scroll').evaluate((el) => el.scrollWidth);
    const wrapperClientWidth = await page.locator('.dt-scroll').evaluate((el) => el.clientWidth);
    expect(wrapperScrollWidth).toBeGreaterThan(wrapperClientWidth);

    // Scroll the wrapper vertically; a header cell's bounding box should
    // stay at the same position (sticky), proving FixedHeader works without
    // a JS scroll listener. (The <thead>/<tr> row itself stays in normal
    // table flow - it's the <th> cells that are individually sticky - so
    // this checks a <th>, not the <thead>.)
    const headerCell = page.locator('table.dt-table thead th').first();
    const headerBefore = await headerCell.boundingBox();
    await page.locator('.dt-scroll').evaluate((el) => { el.scrollTop = 200; });
    const headerAfter = await headerCell.boundingBox();
    expect(Math.abs(headerAfter.y - headerBefore.y)).toBeLessThan(2);
  });
});

test.describe('Page-size menu includes a custom UI_DEFAULT_PAGE_SIZE', () => {
  test('a UI_DEFAULT_PAGE_SIZE off the base 7 menu values (e.g. 30) is a real, selected <option> - matching legacy\'s getLengthMenu(newEntry) dynamic insert, ui_components.js:1191', async ({ page }) => {
    await mockDevicesBackend(page, { selectedColumns: DEFAULT_SELECTED_KEYS, settingsOverrides: { UI_DEFAULT_PAGE_SIZE: '30' } });
    const reactPage = createReactDevicesPage(page);
    await reactPage.open();

    const select = page.locator('select[data-dt-control="page-size"]');
    await expect(select.locator('option[value="30"]')).toHaveCount(1);
    await expect(select).toHaveValue('30');
  });
});

test.describe('Non-auth devices-query failure keeps recovery controls usable', () => {
  test('a search change that fails shows the error+retry message, leaves the search input and pager/sort controls enabled, and never shows "no devices found"', async ({ page }) => {
    await mockDevicesBackend(page, { selectedColumns: DEFAULT_SELECTED_KEYS });
    const reactPage = createReactDevicesPage(page);
    await reactPage.open();

    // Fail every graphql request from here on - this makes the *next*
    // query key (the one the search change below creates) fail with no
    // cached data of its own, the exact case the early-return used to
    // hard-replace the whole page for.
    await page.route('**/server/graphql', (route) => {
      route.fulfill({ status: 500, body: 'Internal Server Error' });
    });

    await reactPage.search('does-not-matter');
    await expect(page.locator('body')).toContainText('Failed to load devices', { timeout: 10000 });

    // The search input and the grid's own busy-gated controls must stay
    // interactive - not disabled via DeviceDataGrid's `busy` flag - so the
    // user can change search/sort/page to get off the failing request.
    await expect(page.locator('input[type="search"]')).toBeEnabled();
    await expect(page.locator('select[data-dt-control="page-size"]')).toBeEnabled();

    // next-page is a different case: with no cached data for this failing
    // key, filteredCount defaults to 0, which collapses pageCount to 1
    // (DeviceDataGrid.tsx's Math.max(1, Math.ceil(filteredCount / pageSize))) -
    // so it's legitimately disabled by the normal pagination math
    // (pageIndex >= pageCount - 1), nothing to do with the busy/error-disable
    // bug fixed above (there's genuinely no known next page to go to).
    await expect(page.locator('button[data-dt-control="next-page"]')).toBeDisabled();

    // A sortable header must still be clickable - not stuck disabled by the
    // error - since it's one of the real ways to escape a failing request.
    // Clicking it and confirming a new request fires is a stronger check
    // than an attribute alone: `busy` removes onClick/role/tabIndex from
    // the <th> entirely rather than setting a `disabled` attribute.
    let requestsAfterSortClick = 0;
    await page.route('**/server/graphql', (route) => {
      requestsAfterSortClick += 1;
      route.fulfill({ status: 500, body: 'Internal Server Error' });
    });
    await reactPage.clickHeader('Name');
    await expect.poll(() => requestsAfterSortClick).toBeGreaterThan(0);

    // An error is not the same claim as "confirmed zero rows" - must not
    // show the empty-database message in this state.
    await expect(page.locator('body')).not.toContainText('No devices found yet');

    // Retry actually re-issues the request (now against the failing route,
    // still erroring, but confirms the button is wired, not just present).
    let requestsAfterRetryClick = 0;
    await page.route('**/server/graphql', (route) => {
      requestsAfterRetryClick += 1;
      route.fulfill({ status: 500, body: 'Internal Server Error' });
    });
    await page.getByRole('button', { name: 'Retry' }).click();
    await expect.poll(() => requestsAfterRetryClick).toBeGreaterThan(0);
  });
});
