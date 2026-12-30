const fs = require('fs');
const path = require('path');

// Shared fixture data and the route-mocking helper for the Devices table
// characterization specs (devices-table.spec.js). Mirrors the pattern in
// fixtures.js (Sources/Session Info specs) but kept separate per story 01 -
// see test/e2e/README.md.
//
// Design notes (story 01 "Mock layer" / "Storage between specs"):
// - Every dynamic endpoint devices.php touches is registered by
//   mockDevicesBackend() in one place. Static assets (JS/CSS, the locale
//   JSON) are served by the real Nginx, unmocked.
// - The GraphQL handler is registered for both the legacy PHP proxy
//   (php/server/query_graphql.php) and the direct path the eventual React
//   app will call (server/graphql) - same fixtures serve both adapters.
// - AVAILABLE_COLUMN_KEYS/DEVICE_COLUMN_FIELDS mirror front/js/device-columns.js's
//   DEVICE_COLUMN_FIELDS array position-for-position (confirmed against a live
//   instance's table_settings.json UI_device_columns setOptions value). The
//   positional mapping - not the Device_TableHead_* label text - is what
//   selects the GraphQL field for a given table column, so this file must
//   keep the two arrays aligned by index, not by name, if device-columns.js's
//   order ever changes.

const DEVICE_COLUMN_FIELDS = [
  'devName', 'devOwner', 'devType', 'devIcon', 'devFavorite', 'devGroup',
  'devFirstConnection', 'devLastConnection', 'devLastIP', 'devIsRandomMac',
  'devStatus', 'devMac', 'devIpLong', 'rowid', 'devParentMAC',
  'devParentChildrenCount', 'devLocation', 'devVendor', 'devParentPort',
  'devGUID', 'devSyncHubNode', 'devSite', 'devSSID', 'devSourcePlugin',
  'devPresentLastScan', 'devAlertDown', 'devCustomProps', 'devFQDN',
  'devParentRelType', 'devReqNicsOnline', 'devVlan', 'devPrimaryIPv4',
  'devPrimaryIPv6', 'devFlapping', 'devComments', 'devAlertEvents',
  'devCanSleep', 'devStaticIP',
];

const AVAILABLE_COLUMN_KEYS = [
  'Device_TableHead_Name', 'Device_TableHead_Owner', 'Device_TableHead_Type',
  'Device_TableHead_Icon', 'Device_TableHead_Favorite', 'Device_TableHead_Group',
  'Device_TableHead_FirstSession', 'Device_TableHead_LastSession',
  'Device_TableHead_LastIP', 'Device_TableHead_MAC', 'Device_TableHead_Status',
  'Device_TableHead_MAC_full', 'Device_TableHead_LastIPOrder',
  'Device_TableHead_Rowid', 'Device_TableHead_Parent_MAC',
  'Device_TableHead_Connected_Devices', 'Device_TableHead_Location',
  'Device_TableHead_Vendor', 'Device_TableHead_Port', 'Device_TableHead_GUID',
  'Device_TableHead_SyncHubNodeName', 'Device_TableHead_NetworkSite',
  'Device_TableHead_SSID', 'Device_TableHead_SourcePlugin',
  'Device_TableHead_PresentLastScan', 'Device_TableHead_AlertDown',
  'Device_TableHead_CustomProps', 'Device_TableHead_FQDN',
  'Device_TableHead_ParentRelType', 'Device_TableHead_ReqNicsOnline',
  'Device_TableHead_Vlan', 'Device_TableHead_IPv4', 'Device_TableHead_IPv6',
  'Device_TableHead_Flapping', 'Device_TableHead_Comments',
  'Device_TableHead_AlertEvents', 'Device_TableHead_CanSleep',
  'Device_TableHead_StaticIP',
];

// Default visible-column selection: Name, Type, LastIP, Status, Full MAC,
// FirstSession, LastSession - in this order. Chosen so that "visible
// position 3" (0-based) under this selection lands on Status, matching
// devices-init.js's hardcoded default sort column index (3).
const DEFAULT_SELECTED_KEYS = [
  'Device_TableHead_Name', 'Device_TableHead_Type', 'Device_TableHead_LastIP',
  'Device_TableHead_Status', 'Device_TableHead_MAC_full',
  'Device_TableHead_FirstSession', 'Device_TableHead_LastSession',
];

// Reordered/partially-hidden selection for spec 2 (column order/visibility)
// and spec 3 (sort index maps through column order). Selecting
// Status/Favorite/Name (positions 10, 4, 0) leaves Owner (position 1) hidden
// but "ahead of" Favorite/Status in the default (available-columns) order -
// satisfying spec 3's requirement that a hidden column sit ahead of a
// visible one, so a naive visible-only index would not pass by accident.
const REORDERED_SELECTED_KEYS = [
  'Device_TableHead_Status', 'Device_TableHead_Favorite', 'Device_TableHead_Name',
];

/**
 * Formats a JS array of strings as a Python-style single-quoted list string,
 * matching the format the real backend writes for list-typed settings
 * (confirmed against a live table_settings.json) and that createArray()
 * (front/js/common.js) and the UI_device_columns JSON.parse(...replace(/'/g,'"'))
 * call in devices-init.js both expect.
 * @param {string[]} arr
 * @returns {string}
 */
function pyList(arr) {
  return '[' + arr.map((s) => `'${s}'`).join(', ') + ']';
}

/**
 * Builds the table_settings.json fixture row set for the Devices page.
 * `overrides` is a map of setKey -> setValue, shallow-merged onto the
 * defaults (setOptions is left at its default except for UI_device_columns'
 * paired `selected` override).
 * @param {object} [opts]
 * @param {string[]} [opts.selectedColumns] - UI_device_columns selection/order.
 * @param {object} [opts.overrides] - setKey -> setValue overrides.
 * @returns {Array<{setKey: string, setValue: string, setOptions: string}>}
 */
const DEFAULT_PAGE_SIZE = 10;

function buildSettingsFixture(opts = {}) {
  const selected = opts.selectedColumns || DEFAULT_SELECTED_KEYS;
  const overrides = opts.overrides || {};

  const defaults = {
    API_TOKEN: 'test-api-token',
    GRAPHQL_PORT: '20212',
    UI_LANG: 'English (en_us)',
    TIMEZONE: 'Europe/Berlin',
    UI_LOCALE: 'en-GB',
    UI_DEFAULT_PAGE_SIZE: String(DEFAULT_PAGE_SIZE),
    UI_device_columns: pyList(selected),
    UI_columns_filters: '[]',
    UI_hide_empty: 'False',
    UI_shown_cards: '[]',
    UI_DEV_SECTIONS: '[]',
    // Defaults to 'True' here (unlike production's real default, 'False' -
    // story 03's rollout-toggle PRD) because this whole fixture exists to
    // test /newui/ itself; most specs need it reachable. Specs that
    // specifically test the gate (story 03's own) override this explicitly.
    UI_ENABLE_NEWUI: 'True',
  };

  const merged = { ...defaults, ...overrides };

  const rows = Object.entries(merged).map(([setKey, setValue]) => ({
    setKey,
    setValue,
    setOptions: setKey === 'UI_device_columns' ? pyList(AVAILABLE_COLUMN_KEYS) : '[]',
  }));

  return rows;
}

/**
 * Deterministically generates `count` fixed device records (not random, per
 * story 01's "Fixture or generated data?" decision). devMac is unique and
 * valid; devName is blank for index 0 to exercise the N/A rendering path.
 * @param {number} count
 * @returns {object[]}
 */
function generateDevices(count) {
  const devices = [];
  for (let i = 0; i < count; i++) {
    const hi = (i >> 8) & 0xff;
    const lo = i & 0xff;
    const mac = `aa:bb:cc:dd:${hi.toString(16).padStart(2, '0')}:${lo.toString(16).padStart(2, '0')}`;
    devices.push({
      devMac: mac,
      devName: i === 0 ? '' : `Device ${String(i).padStart(3, '0')}`,
      devType: i % 2 === 0 ? 'Computer' : 'Phone',
      devIcon: '',
      devFavorite: 0,
      devGroup: '',
      devFirstConnection: '2026-01-01 08:00:00',
      devLastConnection: '2026-01-02 09:30:00',
      devLastIP: `192.168.1.${(i % 250) + 1}`,
      devIsRandomMac: 0,
      devStatus: 'online',
      devIpLong: 3232235776 + i,
      rowid: i + 1,
      devParentMAC: '',
      devParentChildrenCount: 0,
      devVendor: 'Acme',
      devPresentLastScan: 1,
      devAlertDown: 0,
      devFlapping: 0,
      devIsNew: 0,
      devIsArchived: 0,
      devIsSleeping: 0,
      devComments: '',
    });
  }
  return devices;
}

// translateHTMLcodes() (common.js) replaces every literal space with the
// unterminated "&nbsp" entity before the date/time cell's HTML is set;
// browsers resolve that to a real U+00A0 (non-breaking space), not a plain
// ASCII space - so the expected strings below are written with normal
// spaces for readability and converted at load time.
function nbsp(s) {
  return s.replace(/ /g, ' ');
}

// Expected rendered text for each TIMESTAMP_DEVICES row's First/Last
// connection cells, with TIMEZONE=Europe/Berlin and UI_LOCALE=en-GB (both
// fixed in the settings fixture). Filled in by hand after running the
// legacy page once and reading the actual rendered text (see the story's
// completion notes) - not computed here, per the story's spec 12 design
// note. The unparseable row's text ("Failed conversion") is recorded as
// whatever legacy renders, not as an endorsement of that behavior.
const TIMESTAMP_EXPECTED = [
  { first: nbsp('01/01/2025, 01:00:00'), last: nbsp('01/01/2025, 01:00:00') }, // unix
  { first: nbsp('05/01/2026, 01:00:00'), last: nbsp('05/01/2026, 11:15:00') }, // DD/MM/YYYY
  { first: nbsp('13/05/2026, 02:00:00'), last: nbsp('13/05/2026, 12:15:00') }, // MM/DD/YYYY-shaped, day>12 so parsed DD/MM
  { first: nbsp('11/02/2026, 12:37:02'), last: nbsp('11/02/2026, 12:37:02') }, // ISO-like
  { first: '', last: '' }, // empty
  { first: nbsp('Failed conversion'), last: nbsp('Failed conversion') }, // unparseable
];

const DEFAULT_DEVICE_COUNT = 120;
const DEFAULT_DEVICES = generateDevices(DEFAULT_DEVICE_COUNT);

// Two devices for spec 9 (row content): index 0 has an empty name (N/A
// rendering), index 1 has a normal name - both with known, fixed values.
const ROW_CONTENT_DEVICES = [
  {
    devMac: 'aa:bb:cc:dd:ee:01', devName: '', devType: 'Computer', devLastIP: '192.168.1.50',
    devStatus: 'online', devPresentLastScan: 1, devAlertDown: 0, devFlapping: 0,
  },
  {
    devMac: 'aa:bb:cc:dd:ee:02', devName: 'Known Device', devType: 'Computer', devLastIP: '192.168.1.51',
    devStatus: 'online', devPresentLastScan: 1, devAlertDown: 0, devFlapping: 0,
  },
];

// Timestamp rendering fixture (spec 12): each input format localizeTimestamp
// accepts, plus an empty value and an unparseable one. Expected strings are
// filled in by hand by running the legacy page once (see completion notes),
// not computed here.
const TIMESTAMP_DEVICES = [
  { devMac: 'aa:bb:cc:dd:ff:01', devName: 'TS Unix', devFirstConnection: '1735689600', devLastConnection: '1735689600' },
  { devMac: 'aa:bb:cc:dd:ff:02', devName: 'TS DDMMYYYY', devFirstConnection: '05/01/2026', devLastConnection: '05/01/2026 10:15' },
  { devMac: 'aa:bb:cc:dd:ff:03', devName: 'TS MMDDYYYY', devFirstConnection: '13/05/2026', devLastConnection: '13/05/2026 10:15' },
  { devMac: 'aa:bb:cc:dd:ff:04', devName: 'TS ISO', devFirstConnection: '2026-02-11 11:37:02', devLastConnection: '2026-02-11T11:37:02Z' },
  { devMac: 'aa:bb:cc:dd:ff:05', devName: 'TS Empty', devFirstConnection: '', devLastConnection: '' },
  { devMac: 'aa:bb:cc:dd:ff:06', devName: 'TS Bad', devFirstConnection: 'not-a-date', devLastConnection: 'not-a-date' },
];

/**
 * True when `url` is one of the two GraphQL endpoints devices.php (legacy)
 * or a future React app (story 02) would call - used both to register the
 * mock route and by specs that need to wait for the devices request
 * specifically (page.waitForResponse), so both adapters share one predicate.
 * @param {string} url
 * @returns {boolean}
 */
function isDevicesGraphQLUrl(url) {
  return url.includes('query_graphql.php') || url.includes('/server/graphql');
}

/**
 * Registers page.route handlers for every dynamic endpoint devices.php
 * touches (confirmed by a live enumeration - see the story's completion
 * notes), with no real DB or scan data involved. Returns `{ getRequests }`
 * so devices-page.js's lastDevicesRequest() can read the GraphQL variables
 * recorded on each POST.
 * @param {import('@playwright/test').Page} page
 * @param {object} [opts]
 * @param {string[]} [opts.selectedColumns] - UI_device_columns selection/order.
 * @param {object} [opts.settingsOverrides] - setKey -> setValue overrides.
 * @param {object[]} [opts.devices] - device records served by the GraphQL handler.
 * @param {number} [opts.dbCount] - overrides recordsTotal (defaults to opts.devices.length).
 * @param {object|function} [opts.devicesResponse] - bypasses paging/sort/search
 *   entirely; either a fixed {devices, count, dbCount} object or a function
 *   of the posted `options` variables returning the same shape.
 * @param {object} [opts.totals] - table_devices_tiles.json counts object.
 * @param {object[]} [opts.filters] - table_devices_filters.json rows ({columnName, columnValue, columnLabel}).
 * @param {object[]} [opts.onlineHistory] - table_online_history.json rows ({scanDate, onlineDevices, downDevices, offlineDevices, archivedDevices}).
 * @param {string[]} [opts.sseConnections] - one raw SSE body (event:/data: blocks) per connection
 *   attempt to /server/sse/state, in order - the Nth connection gets sseConnections[N-1] (or '' once
 *   exhausted). Each delivered body closes after being read (matching a real stream ending), which
 *   is what drives useScanEta.ts's reconnect logic in tests.
 * @param {object} [opts.pluginRunResponse] - overrides the default {success: true} /plugin/*\/run response.
 * @param {number} [opts.pluginRunStatus] - overrides the default 200 /plugin/*\/run status.
 * @param {object} [opts.deviceDeleteResponse] - overrides the default {success: true} /device/*\/delete response.
 * @param {number} [opts.deviceDeleteStatus] - overrides the default 200 /device/*\/delete status.
 * @param {number} [opts.executionQueueStatus] - overrides the default 200 /logs/add-to-execution-queue status.
 * @returns {Promise<{getRequests: () => object[], getSseConnectionCount: () => number, getPluginRunCalls: () => object[], getDeviceDeleteCalls: () => object[], getExecutionQueueCalls: () => object[]}>}
 */
async function mockDevicesBackend(page, opts = {}) {
  const devices = opts.devices || DEFAULT_DEVICES;
  const settingsFixture = buildSettingsFixture({
    selectedColumns: opts.selectedColumns,
    overrides: opts.settingsOverrides,
  });
  const totals = opts.totals || { my_devices: devices.length };
  const filterRows = opts.filters || [];
  const requests = [];
  // devices-page.js's lastDevicesRequest() reads this directly off the page,
  // so the adapter doesn't need the mock handle threaded through it.
  page.__devicesRequests = requests;

  let sseConnectionCount = 0;
  const pluginRunCalls = [];
  const deviceDeleteCalls = [];

  await page.route('**/php/server/app_config.php*', (route) => {
    route.fulfill({ json: { api_token: 'test-api-token', graphql_port: 20212 } });
  });

  await page.route('**/php/server/query_json.php?file=table_settings.json*', (route) => {
    route.fulfill({ json: { data: settingsFixture } });
  });

  await page.route('**/php/server/query_json.php?file=plugins.json*', (route) => {
    route.fulfill({ json: { data: [] } });
  });

  await page.route('**/php/server/query_json.php?file=table_plugins_language_strings.json*', (route) => {
    route.fulfill({ json: { data: [] } });
  });

  await page.route('**/php/server/query_json.php?file=table_devices_tiles.json*', (route) => {
    route.fulfill({ json: { data: [totals] } });
  });

  await page.route('**/php/server/query_json.php?file=table_devices_filters.json*', (route) => {
    route.fulfill({ json: { data: filterRows } });
  });

  // SSE scan-ETA stream - each connection attempt gets the next entry of
  // opts.sseConnections (or an empty body once exhausted), matching a real
  // stream that ends after its queued events are delivered.
  await page.route('**/sse/state*', (route) => {
    const body = (opts.sseConnections || [])[sseConnectionCount] ?? '';
    sseConnectionCount += 1;
    route.fulfill({ status: 200, contentType: 'text/event-stream', body });
  });

  await page.route('**/plugin/*/run', (route) => {
    const prefix = decodeURIComponent(route.request().url().split('/plugin/')[1].split('/run')[0]);
    pluginRunCalls.push({ prefix });
    route.fulfill({ status: opts.pluginRunStatus || 200, json: opts.pluginRunResponse || { success: true } });
  });

  await page.route('**/device/*/delete', (route) => {
    const mac = route.request().url().split('/device/')[1].split('/delete')[0];
    deviceDeleteCalls.push({ mac });
    route.fulfill({ status: opts.deviceDeleteStatus || 200, json: opts.deviceDeleteResponse || { success: true } });
  });

  const executionQueueCalls = [];
  await page.route('**/logs/add-to-execution-queue', (route) => {
    executionQueueCalls.push({ body: route.request().postDataJSON() });
    route.fulfill({ status: opts.executionQueueStatus || 200, json: { success: true } });
  });

  // cacheDevices() (cache.js) must resolve for isAppInitialized() to ever
  // become true - app_state.json and table_devices.json are both load-bearing
  // for this even though neither appears in the PRD's original mock-layer
  // table (a live-enumeration finding - see the story's completion notes).
  await page.route('**/php/server/query_json.php?file=table_devices.json*', (route) => {
    route.fulfill({ json: { data: [] } });
  });

  await page.route('**/php/server/query_json.php?file=app_state.json*', (route) => {
    route.fulfill({
      json: {
        graphQLServerStarted: true,
        settingsImported: 0,
        isNewVersion: false,
        isNewVersionChecked: true,
        checkVersionEnabled: false,
      },
    });
  });

  await page.route('**/php/server/query_json.php?file=table_online_history.json*', (route) => {
    route.fulfill({ json: { data: opts.onlineHistory || [] } });
  });

  await page.route('**/php/server/query_logs.php?file=execution_queue.log*', (route) => {
    route.fulfill({ body: '' });
  });

  await page.route('**/php/server/query_logs.php?file=db_is_locked.log*', (route) => {
    route.fulfill({ body: '0' });
  });

  // The legacy PHP HTML-templating endpoints for tiles/filters - newui/
  // renders both natively from the raw JSON instead (useDeviceTiles.ts/
  // useDeviceFilters.ts), but the legacy page still POSTs to these, so
  // they're mocked defensively here too, so no real backend call happens
  // during a Devices spec either way.
  await page.route('**/php/components/tile_cards.php*', (route) => {
    route.fulfill({ body: '' });
  });
  await page.route('**/php/components/devices_filters.php*', (route) => {
    route.fulfill({ body: '' });
  });

  const graphqlHandler = (route) => {
    const body = JSON.parse(route.request().postData());
    const options = (body.variables && body.variables.options) || {};
    requests.push(options);

    if (opts.devicesResponse) {
      const result = typeof opts.devicesResponse === 'function'
        ? opts.devicesResponse(options)
        : opts.devicesResponse;
      route.fulfill({ json: { data: { devices: result } } });
      return;
    }

    let filtered = devices;
    if (options.search) {
      const needle = String(options.search).toLowerCase();
      filtered = filtered.filter((d) => String(d.devName || '').toLowerCase().includes(needle));
    }
    if (Array.isArray(options.filters)) {
      options.filters.forEach(({ filterColumn, filterValue }) => {
        if (!filterColumn || !filterValue) return;
        filtered = filtered.filter((d) => String(d[filterColumn] ?? '') === String(filterValue));
      });
    }

    const sortSpec = options.sort && options.sort[0];
    if (sortSpec && sortSpec.field) {
      filtered = filtered.slice().sort((a, b) => {
        const av = a[sortSpec.field] ?? '';
        const bv = b[sortSpec.field] ?? '';
        let cmp = av < bv ? -1 : av > bv ? 1 : 0;
        if (String(sortSpec.order).toUpperCase() === 'DESC') cmp = -cmp;
        return cmp;
      });
    }

    const page_ = options.page || 1;
    const limit = options.limit || filtered.length || 1;
    const start = (page_ - 1) * limit;
    const pageItems = filtered.slice(start, start + limit);

    const dbCount = opts.dbCount !== undefined ? opts.dbCount : devices.length;

    route.fulfill({
      json: {
        data: {
          devices: {
            devices: pageItems,
            count: filtered.length,
            dbCount,
          },
        },
      },
    });
  };

  await page.route('**/php/server/query_graphql.php', graphqlHandler);
  await page.route('**/server/graphql', graphqlHandler);

  return {
    getRequests: () => requests,
    getSseConnectionCount: () => sseConnectionCount,
    getPluginRunCalls: () => pluginRunCalls,
    getDeviceDeleteCalls: () => deviceDeleteCalls,
    getExecutionQueueCalls: () => executionQueueCalls,
  };
}

/**
 * Mirrors devices-init.js's main() column-order computation (selected
 * columns first in their chosen order, then every unselected available
 * column appended in its original position order) so specs can
 * independently compute the expected tableColumnOrder for a given
 * UI_device_columns selection, without reimplementing the GraphQL backend.
 * @param {string[]} selectedKeys
 * @param {string[]} [availableKeys]
 * @returns {number[]} Indices into DEVICE_COLUMN_FIELDS/availableKeys.
 */
function computeTableColumnOrder(selectedKeys, availableKeys = AVAILABLE_COLUMN_KEYS) {
  const visible = selectedKeys.map((k) => availableKeys.indexOf(k)).filter((i) => i !== -1);
  const remaining = availableKeys.map((_, i) => i).filter((i) => !visible.includes(i));
  return visible.concat(remaining);
}

/**
 * @param {number} position - 0-based DataTables column-definition index.
 * @param {string[]} selectedKeys
 * @returns {string} The DEVICE_COLUMN_FIELDS field name at that position.
 */
function expectedFieldAtPosition(position, selectedKeys) {
  const order = computeTableColumnOrder(selectedKeys);
  return DEVICE_COLUMN_FIELDS[order[position]];
}

let _langStrings = null;

/**
 * Reads front/php/templates/language/en_us.json once and returns its parsed
 * contents, so specs look up column/empty-state labels from the real
 * localization file at test time instead of hard-coding English text (per
 * the story's "Final check": no spec asserts on a localized string it did
 * not read from en_us.json).
 * @returns {object}
 */
function loadLangStrings() {
  if (_langStrings === null) {
    const file = path.join(__dirname, '..', '..', 'front', 'php', 'templates', 'language', 'en_us.json');
    _langStrings = JSON.parse(fs.readFileSync(file, 'utf8'));
  }
  return _langStrings;
}

/**
 * Looks up a single en_us.json string by key, throwing if it is missing so a
 * typo'd key fails loudly instead of asserting against "undefined".
 * @param {string} key
 * @returns {string}
 */
function str(key) {
  const strings = loadLangStrings();
  if (!(key in strings)) {
    throw new Error(`[devices-fixtures] en_us.json has no key "${key}"`);
  }
  return strings[key];
}

module.exports = {
  DEVICE_COLUMN_FIELDS,
  AVAILABLE_COLUMN_KEYS,
  DEFAULT_SELECTED_KEYS,
  REORDERED_SELECTED_KEYS,
  DEFAULT_PAGE_SIZE,
  DEFAULT_DEVICES,
  DEFAULT_DEVICE_COUNT,
  ROW_CONTENT_DEVICES,
  TIMESTAMP_DEVICES,
  TIMESTAMP_EXPECTED,
  pyList,
  generateDevices,
  buildSettingsFixture,
  isDevicesGraphQLUrl,
  mockDevicesBackend,
  loadLangStrings,
  str,
  computeTableColumnOrder,
  expectedFieldAtPosition,
};
