# Frontend characterization tests

Playwright specs for the Sources tab (Plugin View + Field View), the
Session Info tab, and the Devices table (`devices.php`). These are
characterization tests, not unit tests of internal functions: each one
mocks the relevant GraphQL/REST calls via `page.route()` with fixed fixture
data (no real DB, no seeded scan data) and asserts on rendered, observable
DOM - the same assertions should hold against a future frontend rewrite,
unchanged.

Run against a live NetAlertX instance (defaults to `http://localhost:20211`,
override with `NAX_BASE_URL`):

```
npm install
npx playwright install chromium
npm run test:e2e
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
