// Page-object adapters for the Devices table - one for the legacy
// (DataTables/jQuery) UI, one for the React DOM (story 02) - see
// test/e2e/devices-table.spec.js and the "two-adapter rule" in
// .gemini/internal-docs/PRDs/new-ui/01-devices-characterization-harness.md.
//
// Every DataTables-specific selector lives in createLegacyDevicesPage, every
// React-DOM-specific selector in createReactDevicesPage, never in the spec
// file. The exported `createDevicesPage` picks one or the other based on the
// NAX_NEWUI environment variable, so devices-table.spec.js (which imports
// and calls only `createDevicesPage`) is byte-identical between both runs -
// see the PRD's Test 4.

// Memoized per test file run: the page's NAX_CACHE_VERSION value, read from
// the live served HTML rather than hard-coded (see the PRD's "Storage
// between specs" design note) so a preset localStorage value doesn't get
// wiped by app-init.js's version-mismatch clearCache() path before
// devices-init.js reads nax_parTableRows/nax_parTableOrder.
let _cachedVersion = null;

/**
 * Reads window.NAX_APP_VERSION out of the live-served devices.php HTML via a
 * raw HTTP request (page.request, which bypasses page.route mocks), so the
 * value always matches whatever the running instance actually serves.
 * @param {import('@playwright/test').Page} page
 * @returns {Promise<string>}
 */
async function getNaxCacheVersion(page) {
  if (_cachedVersion !== null) return _cachedVersion;
  const resp = await page.request.get('/devices.php');
  const html = await resp.text();
  const match = html.match(/NAX_APP_VERSION\s*=\s*"([^"]*)"/);
  _cachedVersion = match ? match[1].trim() : 'dev';
  return _cachedVersion;
}

/**
 * Creates the legacy-adapter page object for the Devices table. Construct
 * once per test after registering mockDevicesBackend(page, ...).
 * @param {import('@playwright/test').Page} page
 */
function createLegacyDevicesPage(page) {
  return {
    /**
     * Navigates to devices.php, presetting localStorage (via
     * page.addInitScript, so it's written before any page script runs) and
     * waiting for the table to finish its first render (a row, or the
     * empty-state row, is always present once DataTables' ajax callback runs).
     * @param {object} [opts]
     * @param {string} [opts.hash] - URL hash (without '#'), e.g. 'down'.
     * @param {object} [opts.localStorage] - key -> value pairs to preset.
     */
    async open(opts = {}) {
      const cacheVersion = await getNaxCacheVersion(page);
      await page.addInitScript(([presets, version]) => {
        Object.entries(presets || {}).forEach(([key, value]) => {
          window.localStorage.setItem(key, value);
        });
        // Must be preset together with the caller's keys, in the same
        // init script - otherwise app-init.js's cache-version check wipes
        // localStorage (including the caller's presets) before
        // devices-init.js ever reads them.
        window.localStorage.setItem('nax_cache_version', version);
      }, [opts.localStorage || {}, cacheVersion]);

      const hash = opts.hash ? `#${opts.hash}` : '';
      await page.goto(`/devices.php${hash}`);
      await page.waitForSelector('#tableDevices tbody tr', { timeout: 20000 });
    },

    /** @returns {Promise<string[]>} Visible column header labels, in display order. */
    async headers() {
      return page.locator('#tableDevices thead th:visible').allTextContents();
    },

    /** @returns {Promise<string[][]>} Visible rows as arrays of cell text, in display order. */
    async rows() {
      return page.locator('#tableDevices tbody tr').evaluateAll((trs) => trs.map(
        (tr) => Array.from(tr.querySelectorAll('td')).map((td) => td.textContent.trim()),
      ));
    },

    /**
     * @param {string} mac
     * @returns {Promise<string|null>} The href of the device-name link for the row with this MAC.
     */
    async rowLinkHref(mac) {
      return page.locator(`a[data-mac="${mac}"]`).first().getAttribute('href');
    },

    /** @param {number} n */
    async setPageSize(n) {
      await page.locator('.dataTables_length select').selectOption(String(n));
    },

    /** @param {string} label - exact visible header text. */
    async clickHeader(label) {
      await page.locator('#tableDevices thead th', { hasText: new RegExp(`^${label.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')}$`) }).first().click();
    },

    /** @param {string} text */
    async search(text) {
      const input = page.locator('input[aria-controls="tableDevices"]');
      await input.click();
      await input.fill('');
      await input.pressSequentially(text);
    },

    async goToNextPage() {
      await page.locator('#tableDevices_next a').click();
    },

    /** @returns {Promise<string>} The empty/zero-match message text currently shown. */
    async emptyStateText() {
      return page.locator('#tableDevices tbody td.dataTables_empty').innerText();
    },

    /** @returns {object|undefined} The GraphQL `options` variables object from the most recent devices request. */
    lastDevicesRequest() {
      const requests = page.__devicesRequests || [];
      return requests[requests.length - 1];
    },

    /**
     * @param {string} key - localStorage key.
     * @returns {Promise<string|null>}
     */
    async storage(key) {
      return page.evaluate((k) => window.localStorage.getItem(k), key);
    },
  };
}

/**
 * Creates the React-DOM adapter for the Devices table (story 02) -
 * implements the exact same method set as the legacy adapter above, against
 * /newui/'s markup (see newui/src/components/DeviceDataGrid.tsx, newui/src/pages/devices/DevicesPage.tsx)
 * instead of DataTables/jQuery. Every React-DOM-specific selector lives
 * here, never in the spec file - same "two-adapter rule" as the legacy
 * adapter.
 * @param {import('@playwright/test').Page} page
 */
function createReactDevicesPage(page) {
  return {
    /**
     * Navigates to /newui/, presetting localStorage (via page.addInitScript,
     * so it's written before any page script runs) and waiting for the
     * table's first render (a row, or the empty-state row, is always
     * present once the devices query resolves).
     * @param {object} [opts]
     * @param {string} [opts.hash] - URL hash (without '#'), e.g. 'down'.
     * @param {object} [opts.localStorage] - key -> value pairs to preset.
     */
    async open(opts = {}) {
      await page.addInitScript((presets) => {
        Object.entries(presets || {}).forEach(([key, value]) => {
          window.localStorage.setItem(key, value);
        });
      }, opts.localStorage || {});

      const hash = opts.hash ? `#${opts.hash}` : '';
      await page.goto(`/newui/${hash}`);
      await page.waitForSelector('table.dt-table tbody tr', { timeout: 20000 });
      // The first wait above resolves as soon as ANY <tr> exists - including
      // DeviceDataGrid's own loading-placeholder row (DeviceDataGrid.tsx's
      // isInitialLoad branch), which renders the identical `dt-empty` cell
      // structure as the real empty-db state, just with different text. A
      // caller of open() that immediately reads rows()/headers() after only
      // that first wait could read a still-loading page. aria-busy flips to
      // false only once the devices query has actually settled (not still
      // isLoading, and not showing stale isPlaceholderData from a prior
      // page/sort), so wait for that too before handing back control.
      await page.waitForSelector('table.dt-table[aria-busy="false"]', { timeout: 20000 });
    },

    /** @returns {Promise<string[]>} Visible column header labels, in display order. */
    async headers() {
      return page.locator('table.dt-table thead th').allTextContents();
    },

    /** @returns {Promise<string[][]>} Visible rows as arrays of cell text, in display order. */
    async rows() {
      return page.locator('table.dt-table tbody tr').evaluateAll((trs) => trs.map(
        (tr) => Array.from(tr.querySelectorAll('td')).map((td) => td.textContent.trim()),
      ));
    },

    /**
     * @param {string} mac
     * @returns {Promise<string|null>} The href of the device-name link for the row with this MAC.
     */
    async rowLinkHref(mac) {
      return page.locator(`a[data-mac="${mac}"]`).first().getAttribute('href');
    },

    /** @param {number} n */
    async setPageSize(n) {
      await page.locator('select[data-dt-control="page-size"]').selectOption(String(n));
    },

    /** @param {string} label - exact visible header text. */
    async clickHeader(label) {
      await page.locator('table.dt-table thead th', { hasText: new RegExp(`^${label.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')}$`) }).first().click();
    },

    /** @param {string} text */
    async search(text) {
      // aria-label is now localized through useStrings() ('Gen_Search',
      // "Search" in en_us.json) rather than the literal "search devices" -
      // select by type instead of the label text, which is now dynamic.
      const input = page.locator('input[type="search"]');
      await input.click();
      await input.fill('');
      await input.pressSequentially(text);
    },

    async goToNextPage() {
      await page.locator('button[data-dt-control="next-page"]').click();
    },

    /** @returns {Promise<string>} The empty/zero-match message text currently shown. */
    async emptyStateText() {
      return page.locator('.dt-empty').innerText();
    },

    /** @returns {object|undefined} The GraphQL `options` variables object from the most recent devices request. */
    lastDevicesRequest() {
      const requests = page.__devicesRequests || [];
      return requests[requests.length - 1];
    },

    /**
     * @param {string} key - localStorage key.
     * @returns {Promise<string|null>}
     */
    async storage(key) {
      return page.evaluate((k) => window.localStorage.getItem(k), key);
    },
  };
}

/**
 * Selects the legacy or React-DOM adapter based on which UI is under test -
 * the NAX_NEWUI environment variable (set when running the suite a second
 * time against /newui/, see the PRD's Test 4: "Story 01's twelve specs
 * pass against both / (legacy adapter) and /newui/ (React adapter) on a
 * live instance"). devices-table.spec.js imports this under the name
 * `createDevicesPage` and never branches on the UI itself, and the spec
 * file is not edited between the two runs - that is the two-adapter rule.
 * @param {import('@playwright/test').Page} page
 */
function createDevicesPage(page) {
  return process.env.NAX_NEWUI ? createReactDevicesPage(page) : createLegacyDevicesPage(page);
}

module.exports = { createDevicesPage, createLegacyDevicesPage, createReactDevicesPage };
