// Characterization specs for the legacy Devices table (devices.php). Twelve
// specs per .gemini/internal-docs/PRDs/new-ui/01-devices-characterization-harness.md,
// each naming the code it characterizes. Assertions go through the
// devices-page.js adapter's semantic helpers only, never through DataTables
// selectors directly - see that PRD's "two-adapter rule". Story 02 adds a
// second adapter for the React DOM; this spec file does not change then.
const { test, expect } = require('@playwright/test');
const { createDevicesPage } = require('./devices-page');
const {
  mockDevicesBackend,
  isDevicesGraphQLUrl,
  DEFAULT_SELECTED_KEYS,
  REORDERED_SELECTED_KEYS,
  DEFAULT_DEVICES,
  DEFAULT_PAGE_SIZE,
  ROW_CONTENT_DEVICES,
  TIMESTAMP_DEVICES,
  TIMESTAMP_EXPECTED,
  computeTableColumnOrder,
  expectedFieldAtPosition,
  str,
} = require('./devices-fixtures');

// Column index (within DEFAULT_SELECTED_KEYS' display order) of each header,
// used to index into rows()' cell-text arrays below.
const COL = { Name: 0, Type: 1, LastIP: 2, Status: 3, MacFull: 4, First: 5, Last: 6 };

test.describe('1. default request shape', () => {
  test('page, limit, search, status, filters and sort match devices-init.js/devices-table.js defaults', async ({ page }) => {
    await mockDevicesBackend(page, { selectedColumns: DEFAULT_SELECTED_KEYS });
    const devicesPage = createDevicesPage(page);
    await devicesPage.open();

    const req = devicesPage.lastDevicesRequest();
    expect(req.page).toBe(1);
    expect(req.limit).toBe(DEFAULT_PAGE_SIZE);
    expect(req.search).toBe('');
    expect(req.status).toBe('my_devices');
    expect(req.filters).toEqual([]);
    expect(req.sort).toEqual([
      { field: expectedFieldAtPosition(3, DEFAULT_SELECTED_KEYS), order: 'DESC' },
    ]);
  });
});

test.describe('2. column order and visibility', () => {
  test('headers equal the selected columns, in the setting\'s order, nothing else visible', async ({ page }) => {
    await mockDevicesBackend(page, { selectedColumns: DEFAULT_SELECTED_KEYS });
    const devicesPage = createDevicesPage(page);
    await devicesPage.open();

    const expectedLabels = DEFAULT_SELECTED_KEYS.map((k) => str(k));
    expect(await devicesPage.headers()).toEqual(expectedLabels);
  });

  test('a different selection/order produces different headers', async ({ page }) => {
    await mockDevicesBackend(page, { selectedColumns: REORDERED_SELECTED_KEYS });
    const devicesPage = createDevicesPage(page);
    await devicesPage.open();

    const expectedLabels = REORDERED_SELECTED_KEYS.map((k) => str(k));
    expect(await devicesPage.headers()).toEqual(expectedLabels);
  });
});

test.describe('3. sort index maps through column order', () => {
  test('clicking a header sends that header\'s field, not the field at its raw DEVICE_COLUMN_FIELDS index', async ({ page }) => {
    // REORDERED_SELECTED_KEYS leaves a hidden column (Owner) ahead of visible
    // ones in the default/available order, so a naive index-only lookup
    // would not pass by accident.
    await mockDevicesBackend(page, { selectedColumns: REORDERED_SELECTED_KEYS });
    const devicesPage = createDevicesPage(page);
    await devicesPage.open();

    const statusLabel = str('Device_TableHead_Status');
    await Promise.all([
      page.waitForResponse((r) => isDevicesGraphQLUrl(r.url())),
      devicesPage.clickHeader(statusLabel),
    ]);

    expect(devicesPage.lastDevicesRequest().sort[0].field).toBe(
      expectedFieldAtPosition(0, REORDERED_SELECTED_KEYS), // devStatus
    );
  });

  test('companion: a preset raw index resolves to different fields under different UI_device_columns selections (default fixture)', async ({ page }) => {
    await mockDevicesBackend(page, { selectedColumns: DEFAULT_SELECTED_KEYS });
    const devicesPage = createDevicesPage(page);
    await devicesPage.open({ localStorage: { nax_parTableOrder: JSON.stringify([[3, 'desc']]) } });

    expect(devicesPage.lastDevicesRequest().sort[0].field).toBe(
      expectedFieldAtPosition(3, DEFAULT_SELECTED_KEYS),
    );
  });

  test('companion: same preset raw index, reordered fixture', async ({ page }) => {
    await mockDevicesBackend(page, { selectedColumns: REORDERED_SELECTED_KEYS });
    const devicesPage = createDevicesPage(page);
    await devicesPage.open({ localStorage: { nax_parTableOrder: JSON.stringify([[3, 'desc']]) } });

    const defaultField = expectedFieldAtPosition(3, DEFAULT_SELECTED_KEYS);
    const reorderedField = expectedFieldAtPosition(3, REORDERED_SELECTED_KEYS);
    expect(reorderedField).not.toBe(defaultField); // the quirk: same index, different field
    expect(devicesPage.lastDevicesRequest().sort[0].field).toBe(reorderedField);
  });
});

test.describe('4. page size', () => {
  test('defaults to UI_DEFAULT_PAGE_SIZE when no storage preset exists', async ({ page }) => {
    await mockDevicesBackend(page);
    const devicesPage = createDevicesPage(page);
    await devicesPage.open();

    expect(devicesPage.lastDevicesRequest().limit).toBe(DEFAULT_PAGE_SIZE);
  });

  test('a preset nax_parTableRows wins over the setting', async ({ page }) => {
    await mockDevicesBackend(page);
    const devicesPage = createDevicesPage(page);
    await devicesPage.open({ localStorage: { nax_parTableRows: '25' } });

    expect(devicesPage.lastDevicesRequest().limit).toBe(25);
  });

  test('choosing another size sends the new limit and writes nax_parTableRows immediately', async ({ page }) => {
    await mockDevicesBackend(page);
    const devicesPage = createDevicesPage(page);
    await devicesPage.open();

    await Promise.all([
      page.waitForResponse((r) => isDevicesGraphQLUrl(r.url())),
      devicesPage.setPageSize(25),
    ]);

    expect(devicesPage.lastDevicesRequest().limit).toBe(25);
    expect(await devicesPage.storage('nax_parTableRows')).toBe('25');
  });
});

test.describe('5. sort persistence', () => {
  test('clicking a header writes nax_parTableOrder as [[index, direction]]', async ({ page }) => {
    await mockDevicesBackend(page, { selectedColumns: DEFAULT_SELECTED_KEYS });
    const devicesPage = createDevicesPage(page);
    await devicesPage.open();

    const nameLabel = str('Device_TableHead_Name');
    await Promise.all([
      page.waitForResponse((r) => isDevicesGraphQLUrl(r.url())),
      devicesPage.clickHeader(nameLabel),
    ]);

    const order = computeTableColumnOrder(DEFAULT_SELECTED_KEYS);
    const expectedIndex = order.indexOf(0); // devName's position in the full column order
    const stored = JSON.parse(await devicesPage.storage('nax_parTableOrder'));
    expect(stored).toEqual([[expectedIndex, 'asc']]);
  });

  test('presetting nax_parTableOrder changes the first request\'s sort', async ({ page }) => {
    await mockDevicesBackend(page, { selectedColumns: DEFAULT_SELECTED_KEYS });
    const devicesPage = createDevicesPage(page);
    await devicesPage.open({ localStorage: { nax_parTableOrder: JSON.stringify([[0, 'asc']]) } });

    expect(devicesPage.lastDevicesRequest().sort).toEqual([
      { field: expectedFieldAtPosition(0, DEFAULT_SELECTED_KEYS), order: 'ASC' },
    ]);
  });
});

test.describe('6. search', () => {
  test('typing sends search once, after the idle delay - not per keystroke', async ({ page }) => {
    const mock = await mockDevicesBackend(page);
    const devicesPage = createDevicesPage(page);
    await devicesPage.open();

    const before = mock.getRequests().length;
    await Promise.all([
      page.waitForResponse((r) => isDevicesGraphQLUrl(r.url())),
      devicesPage.search('Device 010'),
    ]);
    // Grace period: if the debounce were broken (one request per keystroke),
    // extra requests would land here instead of nowhere.
    await page.waitForTimeout(150);

    expect(mock.getRequests().length).toBe(before + 1);
    expect(devicesPage.lastDevicesRequest().search).toBe('Device 010');
  });
});

test.describe('7. status from the URL hash', () => {
  test('#down sends status: down', async ({ page }) => {
    await mockDevicesBackend(page);
    const devicesPage = createDevicesPage(page);
    await devicesPage.open({ hash: 'down' });

    expect(devicesPage.lastDevicesRequest().status).toBe('down');
  });

  test('no hash sends status: my_devices', async ({ page }) => {
    await mockDevicesBackend(page);
    const devicesPage = createDevicesPage(page);
    await devicesPage.open();

    expect(devicesPage.lastDevicesRequest().status).toBe('my_devices');
  });

  test('#down?x=1 sends status: down', async ({ page }) => {
    await mockDevicesBackend(page);
    const devicesPage = createDevicesPage(page);
    await devicesPage.open({ hash: 'down?x=1' });

    expect(devicesPage.lastDevicesRequest().status).toBe('down');
  });
});

test.describe('8. pagination', () => {
  test('with count = 120 and page size 25, the next-page control sends page: 2', async ({ page }) => {
    await mockDevicesBackend(page); // DEFAULT_DEVICES.length === 120
    const devicesPage = createDevicesPage(page);
    await devicesPage.open();

    await Promise.all([
      page.waitForResponse((r) => isDevicesGraphQLUrl(r.url())),
      devicesPage.setPageSize(25),
    ]);
    await Promise.all([
      page.waitForResponse((r) => isDevicesGraphQLUrl(r.url())),
      devicesPage.goToNextPage(),
    ]);

    expect(devicesPage.lastDevicesRequest().page).toBe(2);
    expect(devicesPage.lastDevicesRequest().limit).toBe(25);
  });
});

test.describe('9. row content', () => {
  test('name cell links to deviceDetails.php?mac=, MAC/name cells show fixture values, empty name renders N/A', async ({ page }) => {
    await mockDevicesBackend(page, { devices: ROW_CONTENT_DEVICES, selectedColumns: DEFAULT_SELECTED_KEYS });
    const devicesPage = createDevicesPage(page);
    await devicesPage.open();

    const rows = await devicesPage.rows();
    expect(rows.length).toBe(2);

    const [emptyNameRow, knownRow] = rows;
    expect(emptyNameRow[COL.Name]).toBe('N/A');
    expect(emptyNameRow[COL.MacFull]).toBe('aa:bb:cc:dd:ee:01');

    expect(knownRow[COL.Name]).toBe('Known Device');
    expect(knownRow[COL.MacFull]).toBe('aa:bb:cc:dd:ee:02');

    expect(await devicesPage.rowLinkHref('aa:bb:cc:dd:ee:02')).toBe('deviceDetails.php?mac=aa:bb:cc:dd:ee:02');
  });
});

test.describe('10. empty states', () => {
  test('dbCount = 0 shows the empty-table message', async ({ page }) => {
    await mockDevicesBackend(page, { devices: [], dbCount: 0 });
    const devicesPage = createDevicesPage(page);
    await devicesPage.open();

    // The emptyTable message's ETA line can change after a real SSE push
    // from the live backend (out of this story's scope - SSE refresh is
    // story 04), so this asserts the stable title text, not the full message.
    expect(await devicesPage.emptyStateText()).toContain(str('Device_NoData_Title'));
  });

  test('dbCount > 0 with count = 0 shows the no-match message', async ({ page }) => {
    await mockDevicesBackend(page, {
      devices: DEFAULT_DEVICES,
      devicesResponse: { devices: [], count: 0, dbCount: DEFAULT_DEVICES.length },
    });
    const devicesPage = createDevicesPage(page);
    await devicesPage.open();

    expect(await devicesPage.emptyStateText()).toBe(str('Device_NoMatch_Title'));
  });
});

test.describe('11. ntx_visible_macs', () => {
  test('equals the comma-joined MACs of the shown rows, in display order, after the page is navigated away', async ({ page }) => {
    await mockDevicesBackend(page);
    const devicesPage = createDevicesPage(page);
    await devicesPage.open();

    const rows = await devicesPage.rows();
    const expectedMacs = rows.map((r) => r[COL.MacFull]).join(',');

    // A real same-origin navigation fires the page's beforeunload handler
    // (whatever mechanism an adapter uses to persist this key) before the
    // new document's scripts run, so reading storage() afterward - same
    // origin, same localStorage - reflects the write from the old page.
    // Goes through the adapter's open() (not a raw page.goto/selector) so
    // this spec stays portable to story 02's React adapter unchanged.
    await devicesPage.open();

    expect(await devicesPage.storage('ntx_visible_macs')).toBe(expectedMacs);
  });
});

test.describe('12. timestamp rendering', () => {
  test('each input format localizeTimestamp accepts renders the expected text', async ({ page }) => {
    await mockDevicesBackend(page, { devices: TIMESTAMP_DEVICES, selectedColumns: DEFAULT_SELECTED_KEYS });
    const devicesPage = createDevicesPage(page);
    await devicesPage.open();

    const rows = await devicesPage.rows();
    expect(rows.length).toBe(TIMESTAMP_DEVICES.length);

    // Expected strings are fixed by hand (see devices-fixtures.js
    // TIMESTAMP_EXPECTED), obtained by running the legacy page once - not
    // computed here.
    rows.forEach((row, i) => {
      expect(row[COL.First]).toBe(TIMESTAMP_EXPECTED[i].first);
      expect(row[COL.Last]).toBe(TIMESTAMP_EXPECTED[i].last);
    });
  });
});
