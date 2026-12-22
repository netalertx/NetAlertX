// Story 03 (rollout-toggle)-specific tests: the UI_ENABLE_NEWUI setting's
// effect on (a) the legacy sidebar nav link's visibility and (b) the React
// gate (disabled message vs. banner+table) on /newui/ itself. Not added to
// devices-table.spec.js (locked by the two-adapter rule, scoped to the
// Devices table only, not the sidebar) or newui-spike.spec.js (story 02's
// own tests) - this story gets its own file, same precedent as story 02.
const { test, expect } = require('@playwright/test');
const { createLegacyDevicesPage, createReactDevicesPage } = require('./devices-page');
const { mockDevicesBackend, DEFAULT_SELECTED_KEYS } = require('./devices-fixtures');

test.describe('Legacy nav link visibility', () => {
  test('UI_ENABLE_NEWUI off (default): #navNewUi is hidden on devices.php', async ({ page }) => {
    await mockDevicesBackend(page, {
      selectedColumns: DEFAULT_SELECTED_KEYS,
      settingsOverrides: { UI_ENABLE_NEWUI: 'False' },
    });
    await createLegacyDevicesPage(page).open();

    await expect(page.locator('#navNewUi')).toHaveClass(/hidden/);
    await expect(page.locator('#navNewUi')).not.toBeVisible();
  });

  test('UI_ENABLE_NEWUI on: #navNewUi is visible and links to /newui/', async ({ page }) => {
    await mockDevicesBackend(page, {
      selectedColumns: DEFAULT_SELECTED_KEYS,
      settingsOverrides: { UI_ENABLE_NEWUI: 'True' },
    });
    await createLegacyDevicesPage(page).open();

    const navLink = page.locator('#navNewUi a');
    await expect(page.locator('#navNewUi')).toBeVisible();
    await expect(navLink).toHaveAttribute('href', '/newui/');
  });
});

test.describe('React gate', () => {
  test('UI_ENABLE_NEWUI off: /newui/ shows the disabled message and issues no /server/graphql request', async ({ page }) => {
    const graphqlCalls = [];
    await mockDevicesBackend(page, {
      selectedColumns: DEFAULT_SELECTED_KEYS,
      settingsOverrides: { UI_ENABLE_NEWUI: 'False' },
    });
    await page.route('**/server/graphql', (route) => {
      graphqlCalls.push(route.request());
      route.fulfill({ json: { data: { devices: { devices: [], count: 0, dbCount: 0 } } } });
    });

    // Not createReactDevicesPage(page).open(): its open() waits for
    // table.dt-table tbody tr, which never renders when the gate is off.
    await page.goto('/newui/');

    await expect(page.locator('body')).toContainText('This experimental interface is currently off');
    expect(graphqlCalls.length).toBe(0);
  });

  test('UI_ENABLE_NEWUI on: the banner and the Devices table both render', async ({ page }) => {
    await mockDevicesBackend(page, {
      selectedColumns: DEFAULT_SELECTED_KEYS,
      settingsOverrides: { UI_ENABLE_NEWUI: 'True' },
    });
    const reactPage = createReactDevicesPage(page);
    await reactPage.open();

    await expect(page.locator('body')).toContainText("experimental preview of the new Devices page");
    await expect(page.locator('table.dt-table')).toBeVisible();
  });
});
