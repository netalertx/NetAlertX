const { test, expect } = require('@playwright/test');
const { TEST_MAC, mockSourcesBackend } = require('./fixtures');

test('IPv6 validation accepts mapped and compressed addresses and rejects invalid literals', async ({ page }) => {
  await mockSourcesBackend(page);
  await page.goto(`/deviceDetails.php?mac=${encodeURIComponent(TEST_MAC)}`);
  const results = await page.evaluate(() => [
    '::ffff:192.0.2.1', '::ffff:c000:201', '2001:db8::1', '::1', '::',
    '192.0.2.1', '::ffff:192.0.2.999', '2001:db8::1garbage', '2001:::1', '', '::1/path'
  ].map(value => isValidIPv6(value)));
  expect(results).toEqual([true, true, true, true, true, false, false, false, false, false, false]);
});
