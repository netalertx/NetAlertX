// Playwright config for the test/e2e/ characterization suite - see
// test/e2e/README.md for the full scope (Sources/Session Info, two
// synthetic device-navigation regressions, and the Devices table specs
// added by the new-UI epic's story 01). baseURL points at a running
// NetAlertX instance (devcontainer nginx by default); nearly every spec
// mocks its own GraphQL/REST calls via page.route(), so no real DB or
// seeded scan data is required - the one exception is newui-spike.spec.js's
// Test 6, which needs a real backend with UI_ENABLE_NEWUI on and at least
// one real device (see test/e2e/README.md's "Live-backend prerequisites").
const { defineConfig } = require('@playwright/test');

module.exports = defineConfig({
  testDir: 'test/e2e',
  timeout: 30000,
  use: {
    baseURL: process.env.NAX_BASE_URL || 'http://localhost:20211',
  },
});
