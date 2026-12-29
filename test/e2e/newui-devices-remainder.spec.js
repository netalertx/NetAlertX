// The Devices page's deferred cell renderers (status badge icon, devIcon,
// devParentMAC chip+hover, devIpLong, the anonymizeDev/anonymizeMac/
// anonymizeIp CSS hooks), tiles, filter dropdowns, the devCustomProps action
// cell, and SSE-driven scan-ETA/refetch - not added to newui-spike.spec.js
// (scoped to its own narrower test set) or devices-table.spec.js (locked by
// the two-adapter rule), hence its own file.
const { test, expect } = require('@playwright/test');
const { createReactDevicesPage } = require('./devices-page');
const { mockDevicesBackend, DEFAULT_SELECTED_KEYS } = require('./devices-fixtures');

const ICON_HTML = '<i class="fa-solid fa-laptop"></i>';
const VALID_ICON_B64 = Buffer.from(ICON_HTML, 'utf8').toString('base64');

/**
 * Builds a devCustomProps-shaped base64 payload from a plain array of
 * {CUSTPROP_*} objects, one per visible action (decodeCustomProps.ts's
 * expected shape: an array of groups, each group an array of single-key
 * objects).
 * @param {object[]} props - plain {CUSTPROP_show, CUSTPROP_type, ...} objects, one per action.
 * @returns {string} the base64-encoded JSON payload.
 */
function buildCustomProps(props) {
  const groups = props.map((prop) => Object.entries(prop).map(([k, v]) => ({ [k]: v })));
  return Buffer.from(JSON.stringify(groups), 'utf8').toString('base64');
}

/**
 * Builds one SSE connection body from a list of {event, data} pairs, in the
 * raw `event:`/`data:` wire format useScanEta.ts's processEvent() parses.
 * @param {{event: string, data: object}[]} events
 * @returns {string}
 */
function sseBody(events) {
  return events.map(({ event, data }) => `event: ${event}\ndata: ${JSON.stringify(data)}\n\n`).join('');
}

/**
 * A minimal device record - only the fields a given test actually needs,
 * with sane defaults for the rest (mock routes don't validate against the
 * real GraphQL schema, so a partial object is fine).
 * @param {object} overrides
 * @returns {object}
 */
function device(overrides) {
  return {
    devMac: 'aa:bb:cc:dd:ee:01',
    devName: 'Device A',
    devType: 'Computer',
    devIcon: '',
    devFavorite: 0,
    devFirstConnection: '2026-01-01 08:00:00',
    devLastConnection: '2026-01-02 09:30:00',
    devLastIP: '192.168.1.10',
    devIsRandomMac: 0,
    devStatus: 'online',
    devIpLong: 3232235786,
    devParentMAC: '',
    devParentChildrenCount: 0,
    devVendor: 'Acme',
    devPresentLastScan: 1,
    devAlertDown: 0,
    devFlapping: 0,
    devIsNew: 0,
    devIsArchived: 0,
    devIsSleeping: 0,
    ...overrides,
  };
}

test.describe('Status badge icon', () => {
  test('renders an icon alongside the label, not label-only', async ({ page }) => {
    await mockDevicesBackend(page, { devices: [device({})], selectedColumns: DEFAULT_SELECTED_KEYS });
    const reactPage = createReactDevicesPage(page);
    await reactPage.open();

    const badge = page.locator('table.dt-table tbody tr a.dt-badge').first();
    await expect(badge.locator('i')).toHaveCount(1);
    await expect(badge).not.toHaveText(''); // label still present too
  });
});

test.describe('devIcon cell', () => {
  const selectedColumns = ['Device_TableHead_Name', 'Device_TableHead_Icon', 'Device_TableHead_MAC_full'];

  test('a valid base64 icon decodes and renders', async ({ page }) => {
    await mockDevicesBackend(page, {
      devices: [device({ devMac: 'aa:bb:cc:dd:ee:01', devIcon: VALID_ICON_B64 })],
      selectedColumns,
    });
    const reactPage = createReactDevicesPage(page);
    await reactPage.open();

    await expect(page.locator('table.dt-table tbody tr i.fa-laptop')).toHaveCount(1);
  });

  test('malformed base64 shows the warning-triangle fallback, once per distinct value', async ({ page }) => {
    const consoleWarnings = [];
    page.on('console', (msg) => { if (msg.type() === 'warning') consoleWarnings.push(msg.text()); });

    await mockDevicesBackend(page, {
      devices: [device({ devMac: 'aa:bb:cc:dd:ee:01', devIcon: 'not-valid-base64!!!' })],
      selectedColumns,
    });
    const reactPage = createReactDevicesPage(page);
    await reactPage.open();

    await expect(page.locator('table.dt-table tbody tr i.fa-triangle-exclamation')).toHaveCount(1);
    expect(consoleWarnings.filter((w) => w.includes('Invalid icon data')).length).toBe(1);
  });
});

test.describe('devParentMAC cell', () => {
  const selectedColumns = ['Device_TableHead_Name', 'Device_TableHead_Parent_MAC', 'Device_TableHead_MAC_full'];

  test('a parent MAC present on the page renders the chip with that device\'s badge', async ({ page }) => {
    const parent = device({ devMac: 'aa:bb:cc:dd:ee:01', devName: 'Parent Device', devStatus: 'online' });
    const child = device({ devMac: 'aa:bb:cc:dd:ee:02', devName: 'Child Device', devParentMAC: parent.devMac });
    await mockDevicesBackend(page, { devices: [parent, child], selectedColumns });
    const reactPage = createReactDevicesPage(page);
    await reactPage.open();

    const chip = page.locator('table.dt-table tbody tr', { hasText: 'Child Device' }).locator('.custom-chip');
    await expect(chip).toHaveCount(1);
    await expect(chip).toContainText(parent.devMac);
  });

  test('a valid MAC not present on the current page renders plain text', async ({ page }) => {
    const child = device({ devMac: 'aa:bb:cc:dd:ee:02', devName: 'Child Device', devParentMAC: 'aa:bb:cc:dd:ee:99' });
    await mockDevicesBackend(page, { devices: [child], selectedColumns });
    const reactPage = createReactDevicesPage(page);
    await reactPage.open();

    const row = page.locator('table.dt-table tbody tr', { hasText: 'Child Device' });
    await expect(row.locator('.custom-chip')).toHaveCount(0);
    await expect(row).toContainText('aa:bb:cc:dd:ee:99');
  });

  test('an invalid/empty parent MAC renders the placeholder, not a broken chip', async ({ page }) => {
    const child = device({ devMac: 'aa:bb:cc:dd:ee:02', devName: 'Child Device', devParentMAC: '' });
    await mockDevicesBackend(page, { devices: [child], selectedColumns });
    const reactPage = createReactDevicesPage(page);
    await reactPage.open();

    const row = page.locator('table.dt-table tbody tr', { hasText: 'Child Device' });
    await expect(row.locator('.custom-chip')).toHaveCount(0);
  });
});

test.describe('devIpLong cell', () => {
  test('renders the raw sortable integer with the anonymizeIp class, distinct from devLastIP', async ({ page }) => {
    await mockDevicesBackend(page, {
      devices: [device({ devIpLong: 3232235786 })],
      selectedColumns: ['Device_TableHead_Name', 'Device_TableHead_LastIP', 'Device_TableHead_LastIPOrder'],
    });
    const reactPage = createReactDevicesPage(page);
    await reactPage.open();

    const row = page.locator('table.dt-table tbody tr').first();
    await expect(row.locator('span.anonymizeIp', { hasText: '3232235786' })).toHaveCount(1);
  });
});

test.describe('anonymize* CSS hooks', () => {
  test('Name, MAC and LastIP cells carry anonymizeDev/anonymizeMac/anonymizeIp', async ({ page }) => {
    await mockDevicesBackend(page, { devices: [device({})], selectedColumns: DEFAULT_SELECTED_KEYS });
    const reactPage = createReactDevicesPage(page);
    await reactPage.open();

    const row = page.locator('table.dt-table tbody tr').first();
    await expect(row.locator('.anonymizeDev')).toHaveCount(1);
    await expect(row.locator('.anonymizeMac')).toHaveCount(1);
    await expect(row.locator('.anonymizeIp')).toHaveCount(1);
  });
});

test.describe('Hover card', () => {
  test('hovering a device name shows the card after the debounce, with that device\'s data', async ({ page }) => {
    await mockDevicesBackend(page, {
      devices: [device({ devMac: 'aa:bb:cc:dd:ee:01', devName: 'Hover Target', devLastIP: '10.0.0.5' })],
      selectedColumns: DEFAULT_SELECTED_KEYS,
    });
    const reactPage = createReactDevicesPage(page);
    await reactPage.open();
    void reactPage;

    const link = page.locator('table.dt-table tbody tr a[data-mac]').first();
    await link.hover();
    await expect(page.locator('.hover-card--visible')).toHaveCount(1, { timeout: 2000 });
    await expect(page.locator('.hover-card--visible')).toContainText('Hover Target');
    await expect(page.locator('.hover-card--visible')).toContainText('10.0.0.5');
  });

  test('moving away hides the card', async ({ page }) => {
    await mockDevicesBackend(page, { devices: [device({})], selectedColumns: DEFAULT_SELECTED_KEYS });
    const reactPage = createReactDevicesPage(page);
    await reactPage.open();
    void reactPage;

    const link = page.locator('table.dt-table tbody tr a[data-mac]').first();
    await link.hover();
    await expect(page.locator('.hover-card--visible')).toHaveCount(1, { timeout: 2000 });
    await page.mouse.move(0, 0);
    await expect(page.locator('.hover-card--visible')).toHaveCount(0, { timeout: 1000 });
  });

  test('a fast hover-and-leave never flashes the card', async ({ page }) => {
    await mockDevicesBackend(page, { devices: [device({})], selectedColumns: DEFAULT_SELECTED_KEYS });
    const reactPage = createReactDevicesPage(page);
    await reactPage.open();
    void reactPage;

    const link = page.locator('table.dt-table tbody tr a[data-mac]').first();
    await link.hover();
    await page.mouse.move(0, 0); // leave well before the 300ms show-delay
    await page.waitForTimeout(400);
    await expect(page.locator('.hover-card--visible')).toHaveCount(0);
  });
});

test.describe('Tiles', () => {
  test('render with correct counts, gated by hideEmptyTiles/shownCards', async ({ page }) => {
    await mockDevicesBackend(page, {
      devices: [device({})],
      selectedColumns: DEFAULT_SELECTED_KEYS,
      totals: { my_devices: 2, all: 5, connected: 0, favorites: 1, down: 0 },
      settingsOverrides: {
        UI_hide_empty: 'True',
        UI_shown_cards: "['my_devices', 'all', 'connected', 'favorites', 'down']",
      },
    });
    const reactPage = createReactDevicesPage(page);
    await reactPage.open();

    const tiles = page.locator('#TileCards .tile');
    // connected (0) and down (0) are hidden by UI_hide_empty=True; my_devices/all/favorites remain.
    await expect(tiles).toHaveCount(3);
    await expect(page.locator('#TileCards')).toContainText('2');
    await expect(page.locator('#TileCards')).toContainText('5');
    await expect(page.locator('#TileCards')).not.toContainText('0');
  });

  test('clicking a tile navigates to #<status> with a real reload, not a re-render', async ({ page }) => {
    await mockDevicesBackend(page, {
      devices: [device({})],
      selectedColumns: DEFAULT_SELECTED_KEYS,
      totals: { my_devices: 1, down: 1 },
      settingsOverrides: { UI_shown_cards: "['my_devices', 'down']" },
    });
    const reactPage = createReactDevicesPage(page);
    await reactPage.open();

    // A document-specific marker, set before the click: a real navigation
    // (full reload) creates a fresh document and loses it; a hash-only SPA
    // update never would. More direct than relying on framenavigated alone,
    // which fires for both cases.
    await page.evaluate(() => { window.__navMarker = true; });

    // Clicks the painted .small-box div, not the wrapping <a> - the anchor's
    // own box is 0x0 (a pre-existing legacy quirk, confirmed identical on
    // the live legacy devices.php page: a floated block child inside an
    // inline anchor collapses the anchor's own bounding rect, even though
    // the browser still paints and hit-tests the floated child normally -
    // same reason a real user can click it fine in a real browser).
    await page.locator('#TileCards .tile', { hasText: 'Down' }).locator('.small-box').click();
    await page.waitForURL(/#down$/);
    await expect(page.locator('table.dt-table[aria-busy="false"]')).toHaveCount(1, { timeout: 20000 });

    expect(page.url()).toMatch(/#down$/);
    expect(await page.evaluate(() => window.__navMarker)).toBeUndefined();
  });
});

test.describe('Device presence chart', () => {
  const historyRows = [
    { scanDate: '2026-01-01 10:00:00', onlineDevices: 3, downDevices: 1, offlineDevices: 2, archivedDevices: 0 },
    { scanDate: '2026-01-01 11:00:00', onlineDevices: 4, downDevices: 0, offlineDevices: 1, archivedDevices: 1 },
  ];

  test('renders the box title/canvas and instantiates Chart.js with the row data', async ({ page }) => {
    await mockDevicesBackend(page, {
      devices: [device({})],
      selectedColumns: DEFAULT_SELECTED_KEYS,
      onlineHistory: historyRows,
    });
    const reactPage = createReactDevicesPage(page);
    await reactPage.open();

    await expect(page.locator('#DevicePresence .box-title')).toHaveText('Device presence');
    await expect(page.locator('#OnlineChart')).toHaveCount(1);

    // Chart.js v2 keeps every live instance in its own static registry -
    // reading it back is the only DOM-independent way to confirm `new
    // Chart(...)` actually ran (and didn't throw) against the real row data,
    // since v2 draws onto a <canvas> with no inspectable text DOM.
    const chartData = await page.waitForFunction(() => {
      const instances = window.Chart && window.Chart.instances;
      const instance = instances && Object.values(instances)[0];
      return instance ? instance.data : null;
    }).then((handle) => handle.jsonValue());
    expect(chartData.labels).toHaveLength(2);
    expect(chartData.datasets.map((d) => d.label).sort()).toEqual(['Archived', 'Down', 'Offline', 'Online']);
  });

  test('gates datasets to UI_PRESENCE\'s enabled statuses only', async ({ page }) => {
    await mockDevicesBackend(page, {
      devices: [device({})],
      selectedColumns: DEFAULT_SELECTED_KEYS,
      onlineHistory: historyRows,
      settingsOverrides: { UI_PRESENCE: "['online']" },
    });
    const reactPage = createReactDevicesPage(page);
    await reactPage.open();

    const chartData = await page.waitForFunction(() => {
      const instances = window.Chart && window.Chart.instances;
      const instance = instances && Object.values(instances)[0];
      return instance ? instance.data : null;
    }).then((handle) => handle.jsonValue());
    expect(chartData.datasets.map((d) => d.label)).toEqual(['Online']);
  });
});

test.describe('Filter dropdowns', () => {
  const filterRows = [
    { columnName: 'devType', columnValue: 'Computer', columnLabel: 'Computer' },
    { columnName: 'devType', columnValue: 'Phone', columnLabel: 'Phone' },
  ];

  test('renders one select per columnsFilters entry, sorted and deduplicated', async ({ page }) => {
    await mockDevicesBackend(page, {
      devices: [device({})],
      selectedColumns: DEFAULT_SELECTED_KEYS,
      filters: [...filterRows, { columnName: 'devType', columnValue: 'Phone', columnLabel: 'Phone' }],
      settingsOverrides: { UI_columns_filters: "['Device_TableHead_Type']" },
    });
    const reactPage = createReactDevicesPage(page);
    await reactPage.open();

    const select = page.locator('select[data-column="devType"]');
    await expect(select).toHaveCount(1);
    const options = await select.locator('option').allTextContents();
    expect(options).toEqual(['All', 'Computer', 'Phone']); // sorted, deduped
  });

  test('a numeric-affinity column value (e.g. devGroup, SQLite NUMERIC affinity) does not crash the sort', async ({ page }) => {
    // Simulates the real wire shape for a NUMERIC-affinity column (schema/
    // app.sql's devGroup STRING(10)) - row_to_json/json.dumps serialize a
    // purely-numeric value as a bare JSON number, not a string, so the mock
    // intentionally sends real numbers here rather than numeric-looking
    // strings.
    await mockDevicesBackend(page, {
      devices: [device({})],
      selectedColumns: DEFAULT_SELECTED_KEYS,
      filters: [
        { columnName: 'devGroup', columnValue: 123, columnLabel: 123 },
        { columnName: 'devGroup', columnValue: 456, columnLabel: 456 },
      ],
      settingsOverrides: { UI_columns_filters: "['Device_TableHead_Group']" },
    });
    const reactPage = createReactDevicesPage(page);
    await reactPage.open();

    const select = page.locator('select[data-column="devGroup"]');
    await expect(select).toHaveCount(1);
    const options = await select.locator('option').allTextContents();
    expect(options).toEqual(['All', '123', '456']);
  });

  test('selecting a filter value changes the GraphQL filters variable and resulting rows', async ({ page }) => {
    const computer = device({ devMac: 'aa:bb:cc:dd:ee:01', devName: 'A Computer', devType: 'Computer' });
    const phone = device({ devMac: 'aa:bb:cc:dd:ee:02', devName: 'A Phone', devType: 'Phone' });
    const { getRequests } = await mockDevicesBackend(page, {
      devices: [computer, phone],
      selectedColumns: DEFAULT_SELECTED_KEYS,
      filters: filterRows,
      settingsOverrides: { UI_columns_filters: "['Device_TableHead_Type']" },
    });
    const reactPage = createReactDevicesPage(page);
    await reactPage.open();
    await expect(page.locator('table.dt-table tbody tr')).toHaveCount(2);

    await page.locator('select[data-column="devType"]').selectOption('Phone');
    await expect(page.locator('table.dt-table[aria-busy="false"]')).toHaveCount(1);
    await expect(page.locator('table.dt-table tbody tr')).toHaveCount(1);
    await expect(page.locator('table.dt-table tbody tr')).toContainText('A Phone');

    const last = getRequests()[getRequests().length - 1];
    expect(last.filters).toEqual([{ filterColumn: 'devType', filterValue: 'Phone' }]);
  });
});

test.describe('devCustomProps cell', () => {
  const selectedColumns = ['Device_TableHead_Name', 'Device_TableHead_CustomProps', 'Device_TableHead_MAC_full'];

  test('a CUSTPROP_show:true entry renders its action icon', async ({ page }) => {
    const props = buildCustomProps([
      { CUSTPROP_show: true, CUSTPROP_type: 'link', CUSTPROP_name: 'Open', CUSTPROP_args: '/some-page.php', CUSTPROP_icon: VALID_ICON_B64 },
      { CUSTPROP_show: false, CUSTPROP_type: 'link', CUSTPROP_name: 'Hidden', CUSTPROP_args: '/x', CUSTPROP_icon: VALID_ICON_B64 },
    ]);
    await mockDevicesBackend(page, {
      devices: [device({ devCustomProps: props })],
      selectedColumns,
    });
    const reactPage = createReactDevicesPage(page);
    await reactPage.open();

    await expect(page.locator('.devicePropAction')).toHaveCount(1); // only the CUSTPROP_show:true one
  });

  test('a {{devLastIP}} wildcard resolves against the row and link navigates to it', async ({ page }) => {
    const props = buildCustomProps([
      { CUSTPROP_show: true, CUSTPROP_type: 'link', CUSTPROP_name: 'Ping', CUSTPROP_args: '/ping.php?ip={{devLastIP}}', CUSTPROP_icon: VALID_ICON_B64 },
    ]);
    await mockDevicesBackend(page, {
      devices: [device({ devCustomProps: props, devLastIP: '10.1.2.3' })],
      selectedColumns,
    });
    const reactPage = createReactDevicesPage(page);
    await reactPage.open();

    await page.locator('.devicePropAction').click();
    await page.waitForURL(/ping\.php/);
    expect(page.url()).toContain('ip=10.1.2.3');
  });

  test('link_new_tab opens a new tab at the resolved URL', async ({ page, context }) => {
    const props = buildCustomProps([
      { CUSTPROP_show: true, CUSTPROP_type: 'link_new_tab', CUSTPROP_name: 'Open', CUSTPROP_args: '/some-page.php', CUSTPROP_icon: VALID_ICON_B64 },
    ]);
    await mockDevicesBackend(page, { devices: [device({ devCustomProps: props })], selectedColumns });
    const reactPage = createReactDevicesPage(page);
    await reactPage.open();

    const [newPage] = await Promise.all([
      context.waitForEvent('page'),
      page.locator('.devicePropAction').click(),
    ]);
    await newPage.waitForLoadState();
    expect(newPage.url()).toContain('/some-page.php');
  });

  test('run_plugin calls the plugin run endpoint with the resolved prefix', async ({ page }) => {
    const props = buildCustomProps([
      { CUSTPROP_show: true, CUSTPROP_type: 'run_plugin', CUSTPROP_name: 'Run NMAPDEV', CUSTPROP_args: 'NMAPDEV', CUSTPROP_icon: VALID_ICON_B64 },
    ]);
    const { getPluginRunCalls } = await mockDevicesBackend(page, { devices: [device({ devCustomProps: props })], selectedColumns });
    const reactPage = createReactDevicesPage(page);
    await reactPage.open();

    await page.locator('.devicePropAction').click();
    await expect.poll(() => getPluginRunCalls().length).toBe(1);
    expect(getPluginRunCalls()[0].prefix).toBe('NMAPDEV');
  });

  test('delete_dev confirms before calling the delete endpoint; Cancel makes no call', async ({ page }) => {
    const props = buildCustomProps([
      { CUSTPROP_show: true, CUSTPROP_type: 'delete_dev', CUSTPROP_name: 'Delete', CUSTPROP_args: '', CUSTPROP_icon: VALID_ICON_B64 },
    ]);
    const { getDeviceDeleteCalls } = await mockDevicesBackend(page, {
      devices: [device({ devMac: 'aa:bb:cc:dd:ee:01', devCustomProps: props })],
      selectedColumns,
    });
    const reactPage = createReactDevicesPage(page);
    await reactPage.open();

    await page.locator('.devicePropAction').click();
    const dialog = page.locator('.newui-dialog');
    await expect(dialog).toHaveCount(1);

    await dialog.getByRole('button', { name: 'Cancel', exact: false }).click();
    await expect(dialog).toHaveCount(0);
    expect(getDeviceDeleteCalls()).toEqual([]);

    await page.locator('.devicePropAction').click();
    await page.locator('.newui-dialog').getByRole('button', { name: 'Delete', exact: false }).click();
    await expect.poll(() => getDeviceDeleteCalls().length).toBe(1);
    expect(getDeviceDeleteCalls()[0].mac).toBe('aa:bb:cc:dd:ee:01');
  });

  test('run_plugin returning 403 returns to the sign-in form instead of showing a raw error toast', async ({ page }) => {
    const props = buildCustomProps([
      { CUSTPROP_show: true, CUSTPROP_type: 'run_plugin', CUSTPROP_name: 'Run NMAPDEV', CUSTPROP_args: 'NMAPDEV', CUSTPROP_icon: VALID_ICON_B64 },
    ]);
    await mockDevicesBackend(page, {
      devices: [device({ devCustomProps: props })],
      selectedColumns,
      pluginRunStatus: 403,
      pluginRunResponse: { success: false, error: 'Forbidden' },
    });
    const reactPage = createReactDevicesPage(page);
    await reactPage.open();

    await page.locator('.devicePropAction').click();
    await expect(page.locator('form.newui-login-form')).toBeVisible();
    await expect(page.locator('.newui-toast')).toHaveCount(0);
  });

  test('delete_dev returning 403 returns to the sign-in form instead of showing a raw error toast', async ({ page }) => {
    const props = buildCustomProps([
      { CUSTPROP_show: true, CUSTPROP_type: 'delete_dev', CUSTPROP_name: 'Delete', CUSTPROP_args: '', CUSTPROP_icon: VALID_ICON_B64 },
    ]);
    await mockDevicesBackend(page, {
      devices: [device({ devMac: 'aa:bb:cc:dd:ee:01', devCustomProps: props })],
      selectedColumns,
      deviceDeleteStatus: 403,
      deviceDeleteResponse: { success: false, error: 'Forbidden' },
    });
    const reactPage = createReactDevicesPage(page);
    await reactPage.open();

    await page.locator('.devicePropAction').click();
    await page.locator('.newui-dialog').getByRole('button', { name: 'Delete', exact: false }).click();
    await expect(page.locator('form.newui-login-form')).toBeVisible();
  });

  test('a stale run_plugin auth-failure response from before a cookie re-login does not bounce the now-logged-in user back to sign-in', async ({ page }) => {
    // run_plugin is dispatched under the page's FIRST auth generation and
    // its response is held open (pluginRunGate) until released below - long
    // enough for a Bearer-token failure elsewhere to show the sign-in form,
    // a cookie login to succeed, and the table to come back, all while that
    // first request is still in flight. Only once all of that has already
    // happened does the original request's 403 finally arrive - it must be
    // ignored as superseded, not treated as "the user is logged out again".
    const props = buildCustomProps([
      { CUSTPROP_show: true, CUSTPROP_type: 'run_plugin', CUSTPROP_name: 'Run NMAPDEV', CUSTPROP_args: 'NMAPDEV', CUSTPROP_icon: VALID_ICON_B64 },
    ]);
    let resolvePluginRun;
    const pluginRunGate = new Promise((resolve) => { resolvePluginRun = resolve; });
    let staleTokenNowRejected = false;
    let cookieAuthenticated = false;

    await mockDevicesBackend(page, { devices: [device({ devCustomProps: props })], selectedColumns });
    await page.unroute('**/plugin/*/run');
    await page.route('**/plugin/*/run', async (route) => {
      await pluginRunGate;
      route.fulfill({ status: 403, json: { success: false, error: 'Forbidden' } });
    });
    await page.unroute('**/server/graphql');
    await page.route('**/server/graphql', (route) => {
      const headers = route.request().headers();
      if (staleTokenNowRejected && headers.authorization === 'Bearer test-api-token') {
        route.fulfill({ status: 403, body: 'Forbidden' });
        return;
      }
      route.fulfill({
        json: { data: { devices: { devices: [device({ devCustomProps: props })], count: 1, dbCount: 1 } } },
      });
    });
    await page.route('**/server/api/auth/session*', (route) => {
      route.fulfill({ json: { authenticated: cookieAuthenticated } });
    });
    await page.route('**/server/api/auth/login', (route) => {
      cookieAuthenticated = true;
      route.fulfill({ json: { success: true, username: 'admin', provider: 'local' } });
    });

    const reactPage = createReactDevicesPage(page);
    await reactPage.open();

    // Dispatched under generation 0 - its response won't resolve until
    // resolvePluginRun() is called, below.
    await page.locator('.devicePropAction').click();

    // The Bearer token is superseded and the visitor re-authenticates via
    // the cookie form - this must bump the auth generation to 1.
    staleTokenNowRejected = true;
    await page.locator('input[type="search"]').fill('trigger-a-refetch');
    await expect(page.locator('form.newui-login-form')).toBeVisible({ timeout: 10000 });
    await page.locator('form.newui-login-form input[name="password"]').fill('123456');
    await page.locator('form.newui-login-form button[type="submit"]').click();
    await expect(page.locator('table.dt-table')).toBeVisible({ timeout: 10000 });

    // Now let the stale (generation-0) run_plugin response finally resolve.
    // A fixed delay afterward can't deterministically prove the regression
    // didn't happen - "nothing changed" has no network/DOM event to wait on,
    // and any fixed duration is just a guess at how long React needs to
    // process the response. Instead, force a SECOND, independent,
    // necessarily-later interaction that can only succeed if auth.ready is
    // still true: fill the search input again (only rendered at all while
    // the table/search UI is showing - selector resolution itself fails
    // outright, not just slowly, the moment the page has switched to the
    // sign-in-only view) and wait for the devicesQuery refetch it triggers
    // to actually complete. Both the earlier stale response and this new
    // request/response cycle have to fully settle in the browser before
    // this resolves, so by the time it does there is no remaining window
    // for the stale 403's handling to still be in flight.
    const stalePluginRunResponse = page.waitForResponse((r) => r.url().includes('/plugin/') && r.url().includes('/run'));
    resolvePluginRun();
    await stalePluginRunResponse;

    const confirmationGraphqlResponse = page.waitForResponse((r) => r.url().includes('/server/graphql'), { timeout: 10000 });
    await page.locator('input[type="search"]').fill('confirm-still-authenticated-after-stale-response', { timeout: 10000 });
    await confirmationGraphqlResponse;

    await expect(page.locator('table.dt-table')).toBeVisible();
    await expect(page.locator('form.newui-login-form')).not.toBeVisible();
  });

  test('show_notes displays the name/notes and dismisses on OK', async ({ page }) => {
    const props = buildCustomProps([
      { CUSTPROP_show: true, CUSTPROP_type: 'show_notes', CUSTPROP_name: 'Server Notes', CUSTPROP_args: '', CUSTPROP_notes: 'Rack 3, unit 12', CUSTPROP_icon: VALID_ICON_B64 },
    ]);
    await mockDevicesBackend(page, { devices: [device({ devCustomProps: props })], selectedColumns });
    const reactPage = createReactDevicesPage(page);
    await reactPage.open();

    await page.locator('.devicePropAction').click();
    const dialog = page.locator('.newui-dialog');
    await expect(dialog).toContainText('Server Notes');
    await expect(dialog).toContainText('Rack 3, unit 12');
    await dialog.getByRole('button').click();
    await expect(dialog).toHaveCount(0);
  });
});

test.describe('SSE scan-ETA', () => {
  test('a state_update with next_scan_time updates the ETA text', async ({ page }) => {
    const future = new Date(Date.now() + 65000).toISOString();
    await mockDevicesBackend(page, {
      devices: [device({})],
      selectedColumns: DEFAULT_SELECTED_KEYS,
      settingsOverrides: { }, // plugins.json below provides the enabled device_scanner
      sseConnections: [sseBody([{ event: 'state_update', data: { last_scan_run: 't', next_scan_time: future, currentState: 'Process: Idle' } }])],
    });
    // plugins.json/table_settings.json route order: register after mockDevicesBackend's
    // defensive plugins.json mock below, overriding it specifically for this spec's scanner.
    await page.route('**/php/server/query_json.php?file=plugins.json*', (route) => {
      route.fulfill({ json: { data: [{ plugin_type: 'device_scanner', unique_prefix: 'ARPSCAN' }] } });
    });
    const reactPage = createReactDevicesPage(page);
    await reactPage.open();

    await expect(page.locator('#nextScanEta')).toContainText('1m', { timeout: 5000 });
  });

  test('scanning->idle transition triggers exactly one refetch when the table is empty', async ({ page }) => {
    const { getRequests } = await mockDevicesBackend(page, {
      devicesResponse: { devices: [], count: 0, dbCount: 0 },
      selectedColumns: DEFAULT_SELECTED_KEYS,
    });
    await page.route('**/php/server/query_json.php?file=plugins.json*', (route) => {
      route.fulfill({ json: { data: [{ plugin_type: 'device_scanner', unique_prefix: 'ARPSCAN' }] } });
    });

    // Gated, not delivered on connect: the SSE connection would otherwise
    // race the page's own initial devices fetch (both start around mount
    // time) - if the scanning->idle transition arrives before that first
    // fetch has settled, DevicesPage.tsx's onScanFinished callback correctly
    // no-ops (devicesQuery.data is still undefined, not "zero rows" yet),
    // which this test must not mistake for a bug. Holding the SSE body back
    // until after open() confirms the table has already settled as empty
    // tests the real intended scenario deterministically instead of hoping
    // to win a race.
    let releaseSse;
    const ssePromise = new Promise((resolve) => { releaseSse = resolve; });
    await page.route('**/sse/state*', async (route) => {
      await ssePromise;
      const body = sseBody([
        { event: 'state_update', data: { last_scan_run: 't0', currentState: 'Process: Scanning' } },
        { event: 'state_update', data: { last_scan_run: 't1', currentState: 'Process: Idle' } },
      ]);
      route.fulfill({ status: 200, contentType: 'text/event-stream', body });
    });

    const reactPage = createReactDevicesPage(page);
    await reactPage.open();
    expect(getRequests().length).toBe(1); // only the initial (empty) load so far

    releaseSse();

    await expect.poll(() => getRequests().length, { timeout: 5000 }).toBeGreaterThanOrEqual(2);
    await page.waitForTimeout(300);
    expect(getRequests().length).toBe(2); // exactly one extra refetch
  });

  test('the same transition triggers no refetch when the table has rows', async ({ page }) => {
    const { getRequests } = await mockDevicesBackend(page, {
      devices: [device({})],
      selectedColumns: DEFAULT_SELECTED_KEYS,
      sseConnections: [sseBody([
        { event: 'state_update', data: { last_scan_run: 't0', currentState: 'Process: Scanning' } },
        { event: 'state_update', data: { last_scan_run: 't1', currentState: 'Process: Idle' } },
      ])],
    });
    await page.route('**/php/server/query_json.php?file=plugins.json*', (route) => {
      route.fulfill({ json: { data: [{ plugin_type: 'device_scanner', unique_prefix: 'ARPSCAN' }] } });
    });
    const reactPage = createReactDevicesPage(page);
    await reactPage.open();

    const initialCount = getRequests().length;
    await page.waitForTimeout(1500); // give the SSE handler a chance to process both events
    expect(getRequests().length).toBe(initialCount);
  });

  test('reconnect runs reconcileState() again on the new connection', async ({ page }) => {
    test.setTimeout(25000);
    let appStateFetchCount = 0;
    await mockDevicesBackend(page, {
      devices: [device({})],
      selectedColumns: DEFAULT_SELECTED_KEYS,
      // First connection delivers nothing and closes immediately, forcing a
      // reconnect after the 5s retry delay; the second connection also
      // closes immediately once read - what's under test is that app_state.json
      // (reconcileState's one-shot fetch) is requested again on that second connection.
      sseConnections: ['', ''],
    });
    await page.route('**/php/server/query_json.php?file=app_state.json*', (route) => {
      appStateFetchCount += 1;
      route.fulfill({ json: { graphQLServerStarted: true } });
    });
    const reactPage = createReactDevicesPage(page);
    await reactPage.open();
    void reactPage;

    await expect.poll(() => appStateFetchCount, { timeout: 20000, intervals: [500] }).toBeGreaterThanOrEqual(2);
  });

  test('a 403 from the SSE connection returns to the sign-in form immediately, without retrying', async ({ page }) => {
    let sseAttempts = 0;
    await mockDevicesBackend(page, {
      devices: [device({})],
      selectedColumns: DEFAULT_SELECTED_KEYS,
    });
    await page.route('**/php/server/query_json.php?file=plugins.json*', (route) => {
      route.fulfill({ json: { data: [{ plugin_type: 'device_scanner', unique_prefix: 'ARPSCAN' }] } });
    });
    await page.route('**/sse/state*', (route) => {
      sseAttempts += 1;
      route.fulfill({ status: 403, json: { error: 'Forbidden' } });
    });
    // Not createReactDevicesPage(page).open() - that helper waits for the
    // table's first render, which never happens here: the auth failure
    // fires at mount time, before the table ever settles.
    await page.goto('/newui/');

    // SSE_RETRY_DELAY_MS is 5s - a fix that correctly treats 403 as an auth
    // failure (not a transport error worth retrying) reaches the sign-in
    // form well before that, and never attempts a second connection.
    await expect(page.locator('form.newui-login-form')).toBeVisible({ timeout: 2000 });
    expect(sseAttempts).toBe(1);
  });
});
