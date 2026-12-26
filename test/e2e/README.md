# Frontend characterization tests

Playwright specs for the Sources tab (Plugin View + Field View), the
Session Info tab, and the Devices table (`devices.php`). These are
characterization tests, not unit tests of internal functions: nearly every
one mocks the relevant GraphQL/REST calls via `page.route()` with fixed
fixture data (no real DB, no seeded scan data) and asserts on rendered,
observable DOM - the same assertions should hold against a future frontend
rewrite, unchanged. One exception exists today: `newui-spike.spec.js`'s
Test 6 makes no mocks at all and needs real backend state - see "Live-backend
prerequisites" below before assuming the whole suite is mock-only.

Run against a live NetAlertX instance (defaults to `http://localhost:20211`,
override with `NAX_BASE_URL`):

```
npm install
npx playwright install chromium
npm run test:e2e
```

`npm run test:e2e` (`playwright test`) runs every spec under `test/e2e/`,
including Test 6 above - there's no `testMatch`/`testIgnore` filtering in
`playwright.config.js`. To run everything except that one real-backend test
(e.g. against an instance with `UI_ENABLE_NEWUI` off, or with no devices
yet seeded):

```
npx playwright test --grep-invert "ntx_visible_macs"
```

On a host where the repo is a CIFS mount (no symlink support), plain
`npm install` fails on Playwright's `.bin` symlink - use
`npm install --no-bin-links` instead. That also means the `.bin` symlinks
`npm run test:e2e` depends on don't exist, so run Playwright's CLI directly:

```
node node_modules/@playwright/test/cli.js test --config=playwright.config.js
```

If the devcontainer's Chromium needs to be the OS package (e.g. an Alpine/musl
base where Playwright's downloaded glibc Chromium won't execute), point a
config override's `use.launchOptions.executablePath` at it and pass
`--config=<override>` instead.

Always pass `--workers=1`: a real scheduled scan plugin on a live devcontainer
instance can contend the DB under parallel workers and produce false
timeouts that vanish at `--workers=1`.

## Scope

Scope was deliberately narrow through the first four specs (covering the
Sources / Session Info PRD's acceptance criteria) plus two synthetic
device-navigation regressions (inventory-order, MAC-context - neither tests
a live backend). Story 01 of the new-UI epic
(`.gemini/internal-docs/PRDs/new-ui/01-devices-characterization-harness.md`)
made the deliberate decision to broaden this setup: it added the Devices
table specs (`devices-table.spec.js`, `devices-page.js`, `devices-fixtures.js`)
as the first characterization target for the planned React rewrite, with
`devices-page.js` kept as a page-object adapter so a second (React) adapter
can run the same spec file unchanged in a later story. Do not add further
unrelated specs here without a similar, separate, deliberate decision.

## Status

The original four specs plus the two device-navigation specs: run against a
live devcontainer with `--workers=1`, 8/11 passed. The 3 failures are
pre-existing and unrelated to the Devices table work (not investigated
further, per that story's decision that these specs don't need to pass for
the harness to count):

1. `deep-links.spec.js` - `?tab=<plugin>` deep link: the plugin tab link
   doesn't get the `active` class.
2. `session-info-render.spec.js` - `#sessionInfo_devPrimaryIPv4` renders
   empty instead of the fixture's value.
3. `shared-fetch.spec.js` - `#sessionInfo_knownIps` missing an expected
   `fe80::1` entry.

The 12 Devices table specs (`devices-table.spec.js`) passed against a live
devcontainer with `--workers=1`. See
`01-devices-characterization-harness.md`'s completion notes for the full
run record, the mutation-check result, and the live request-enumeration
findings.

## Live-backend prerequisites

Most specs mock every GraphQL/REST call via `page.route()`, so a bare
`npm run db:init`-style empty instance is enough for them. One spec is a
deliberate exception and needs more than "the app is running":
`newui-spike.spec.js`'s Test 6 (`ntx_visible_macs / device-details
navigation`) makes no mocks at all - it round-trips through the real
GraphQL server against whatever devices are already in the DB, and against
the real `UI_ENABLE_NEWUI` setting (unmocked, so the target instance must
actually have it on, or `/newui/` shows the disabled-gate message instead
of the table and the test's own `page.waitForSelector('table.dt-table
tbody tr', ...)` times out). It self-skips (`test.skip`) if the instance
currently has zero devices rather than failing, so a fresh/empty instance
won't fail the suite on device count alone - but seeing it skip is expected
there, not a sign something is broken; an instance with `UI_ENABLE_NEWUI`
off will fail outright rather than skip, since that's a real
misconfiguration of the thing being tested, not an absence of test data.
Run against an instance with the toggle on and at least one real (scanned
or manually added) device to actually exercise it.

What the test asserts, precisely: it writes the `ntx_visible_macs`
localStorage key in the legacy comma-joined format and confirms
`deviceDetails.php`'s prev/next buttons are present (`toHaveCount(1)`) -
it does not click either button or assert that clicking actually navigates
between devices. Don't read "controls work end to end" into this test
beyond what it checks.

**On a fresh checkout, the build+deploy below is a prerequisite for the
whole New UI suite, not just Test 20.** `front/newui` is gitignored
(`.gitignore:5`) and nothing in devcontainer setup populates it
(`.devcontainer/scripts/setup.sh` never touches `newui/` at all) - so on a
checkout where this has never been run, `front/newui` doesn't exist yet at
all, not even `index.html`. Test 5 (`newui-spike.spec.js:37-40`, `request.get('/newui/index.html')`
expecting `200`) fails on a fresh checkout for exactly that reason, and in
practice so does every other spec that loads anything under `/newui/` -
this isn't a Test-20-specific gap, it's a precondition for running this
suite at all against a checkout that's never been built. Install
dependencies once, same `--no-bin-links` reasoning as this file's own
CIFS-mount note above:

```
cd newui && npm ci --no-bin-links && cd ..
```

Then build and deploy:

```
cd newui && node node_modules/typescript/bin/tsc -b && node node_modules/vite/bin/vite.js build && cd ..
rm -rf front/newui.new && cp -r newui/dist front/newui.new && rm -rf front/newui && mv front/newui.new front/newui
```

Everything through the build is chained with `&&`, so a failing `tsc`/`vite`
step stops before anything is deployed - the currently-served `front/newui`
(if one already exists) is left exactly as it was. The deploy itself builds
into a sibling `front/newui.new` first and swaps it in with a single `mv`,
rather than deleting `front/newui` before the replacement exists, so a
mid-copy failure can't leave the instance serving an empty or partial
directory.

A second, narrower spec additionally needs this build to be *current*, not
just present: `newui-spike.spec.js`'s Test 20 (`<DeviceDataGrid> reuse`)
navigates to `/newui/harness.html` (a test-only Vite entry,
`newui/vite.config.ts`'s second `rollupOptions.input`) and waits for its
table rows with no self-skip - if that page 404s or never renders, the
`page.waitForSelector(...)` call times out and the test fails outright. So
there are two distinct states that matter for this one spec, not one:

- **An existing build from before `harness.html` existed, or any `front/newui`
  whose freshness is in doubt:** re-run the build+deploy above; it produces
  a current `harness.html` the same way it produces a current `index.html`.
- **An instance served from the production Docker image, not this checkout:**
  no amount of rebuilding fixes this. The production image deliberately
  excludes `harness.html` (`Dockerfile`'s `newui-build` stage runs
  `rm -f dist/harness.html dist/assets/harness-*` unconditionally after
  `npm run build`, every time that stage runs) - rebuilding the same,
  unchanged `Dockerfile` reproduces the same exclusion, it does not restore
  the harness. Test 20 only ever passes against an instance whose
  `/newui/` is served directly from this checkout - in practice, the
  devcontainer, where `front/` is the bind-mounted workspace itself
  (`.devcontainer/devcontainer.json`'s `workspaceMount`), not a copy baked
  into an image layer. A real production container (the default
  `docker-compose.yml`, or any install built from the `Dockerfile`) never
  bind-mounts the checkout, so Test 20 simply isn't meant to run against
  that kind of instance at all - not "rebuild it," there is no rebuild that
  changes the outcome.

The failure mode of skipping the harness specifically (as opposed to the
whole fresh-checkout build above) is limited to this one test-only spec -
every other spec's `/newui/` usage goes through `index.html`, which both
this deploy step and the production image always serve.
