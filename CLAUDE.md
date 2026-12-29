# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project

NetAlertX is a network visibility / asset-intelligence platform: continuous device discovery, presence/intruder detection, IPAM drift tracking, notifications, and multi-site sync, aimed at homelabs, MSPs, and NOCs. Backend is Python, the legacy frontend is PHP/vanilla JS served by Nginx, and a new React SPA (`newui/`) is replacing it page by page behind the `UI_ENABLE_NEWUI` toggle. Data lives in SQLite plus flat config files.

## Commands

Almost everything must run **inside the devcontainer** (Docker) — the host machine lacks the runtime environment (DB, `/data/config`, dependencies). Check with `ls -d /workspaces/NetAlertX`; if absent, you're on the host.

```bash
# Full test suite (default — comprehensive coverage over speed, don't optimize for time unless asked)
cd /workspaces/NetAlertX; pytest test/

# One file or directory
pytest test/plugins/test_adguard_export.py
pytest test/plugins/

# Fast/unit-only (only when explicitly asked for "fast"/"quick" tests)
pytest test/ -m 'not docker and not compose and not feature_complete'

# Reset the environment / pick up code changes / get a fresh API_TOKEN
bash /workspaces/NetAlertX/.devcontainer/scripts/setup.sh
sleep 5
python3 -c "from helper import get_setting_value; print(get_setting_value('API_TOKEN'))"

# Lint (settings live in .flake8; the CI lint step is non-blocking and looser, but hold new code to this)
flake8 .

# New UI (React SPA) - run from newui/
npm run build      # tsc -b + vite build, output in newui/dist/
npm run test       # vitest
npm run lint       # eslint

# Browser e2e (Playwright) - run from the repo root; see test/e2e/README.md for
# build/deploy/browser-install prerequisites and why it needs --workers=1
npm run test:e2e -- --workers=1

# Full CI-equivalent run (regenerates devcontainer Dockerfile, rebuilds, runs everything)
./scripts/run_tests_in_docker_environment.sh
```

Rebuild the test image (`docker buildx build -t netalertx-test .`) only if the Dockerfile or dependencies changed — otherwise skip it, it's slow.

Outside the container, most plugin unit tests (`test/plugins/test_*.py`) still run standalone — they stub NetAlertX modules into `sys.modules` before importing the plugin script. See the stubbing pitfall below before adding one.

## Architecture

### Backend layout

- `server/__main__.py` — entry point. `server/plugin.py` — plugin runner/scheduler. `server/api_server/` — Flask + GraphQL API. `server/auth/` — session/token auth (`AuthManager`), the Python replacement for the PHP auth being removed.
- `server/const.py` / `server/config_paths.py` — resolve the three runtime path roots. `server/conf.py` — process-wide config variables (a deliberate workaround for cross-module globals).
- `server/database.py` + `server/db/` — the DB layer: connection setup (`database.py`), `db_helper.py`, schema/migrations (`db_upgrade.py`, `schema_columns.py`, `sync_plugins_tables_sql.py`), `retry.py` (transient-lock retry), `device_filter_columns.py`, `plugin_field_views.py`. `server/models/` — domain handlers on top of it (`DeviceInstance`, `PluginObjectInstance`, `EventInstance`, `NotificationInstance`, `ParametersInstance`, `UserEventsQueueInstance`, ...). Never query the DB from a new place — go through a model or `db_helper.py`. (`api_server/sessions_endpoint.py` still opens its own connection via `get_temp_db_connection()`; treat that as legacy, not a precedent.)
- `server/scan/`, `server/messaging/`, `server/workflows/`, `server/utils/` — scanning pipeline, notification dispatch, the workflow-automation engine, and shared utilities (`utils/datetime_utils.py`'s `timeNowUTC()` is the *only* place `datetime.now()` should be called — everything is stored in UTC).

### Frontend

- `front/` is the legacy UI: PHP + vanilla JS served by Nginx — no build step, no bundler, no `package.json` inside it. Pages are top-level `.php` files; shared logic under `front/php/`. PHP is being removed (see the new-UI epic), so don't grow it.
- `newui/` is the replacement: Vite + React 18 + TypeScript + TanStack Query/Table, laid out as `src/{components,hooks,pages,shared}`, with vitest unit tests in `newui/test/`. `npm run build` emits to `newui/dist/` (git-ignored); the Dockerfile's `newui-build` stage copies it to `front/newui/` in the image, and for local dev it's copied/linked there by hand (also git-ignored; never edit it). The repo root also has a `package.json`/`playwright.config.js` for Playwright e2e specs in `test/e2e/`.
- Epic/story docs live in the git-ignored `.gemini/internal-docs/PRDs/` and `research/` trees; they don't exist on a fresh clone, so never reference them from code or committed docs.

### Data & path conventions

Three distinct roots, each with a different persistence contract — get this wrong and data silently disappears on restart:
- `dbFolderPath` (`/data/db`) — durable. Plugin-internal state (caches, "what did I already do" trackers) belongs here.
- `configPath` (`/data/config`) — durable, user-facing. `app.conf` lives here; config-like plugin artifacts (exports, backups) belong here too.
- `logPath` (`/tmp/log`, plus `/tmp/api`, `/tmp/db_is_locked`, nginx state) — **ephemeral tmpfs**, wiped on every container restart. Never put anything here you need to survive a restart. (`server/plugins/adguard_export`, `unifi_import` were both fixed this way after shipping with state files rooted in `logPath` — check any plugin that opens a file outside its `RESULT_FILE` against this before assuming it's fine.)

All three, plus `dataPath` (`/data`, the bare parent of `dbFolderPath`/`configPath` - avoid writing loose files directly under it; pick one of the two subpaths above instead), are exported from `server/const.py` and importable by any plugin.

### Plugin system (`server/plugins/*/`)

Every plugin is a folder with `config.json` (manifest: settings, data contract, DB column mapping), an optional `script.py`-equivalent, and a `README.md`. Start from `server/plugins/__template/`. Full reference: `docs/PLUGINS_DEV.md` (its "Conventions Checklist" section is CI-enforced — see below).

Non-obvious things that have caused real, shipped bugs in this codebase:

- **`RUN_TIMEOUT` is the whole subprocess's kill-timeout, enforced by `server/plugin.py`, not a safe per-call HTTP/subprocess timeout.** A plugin that loops over N things and reuses `RUN_TIMEOUT` as each individual call's timeout can have one slow call burn the whole budget and get SIGKILLed before it writes its result file — silently losing the entire run. Two correct answers depending on the loop shape:
  - Looping over a **config-declared, known-length list** (e.g. a subnets setting) → mark that `params[]` entry `"timeoutMultiplier": true` in `config.json`; the framework scales the *outer* kill-timeout by the list length. See `arp_scan/config.json`.
  - Looping over a **runtime-variable-length collection** (e.g. a notification queue) → `plugin_helper.per_item_timeout(run_timeout, item_count)` divides the *inner* per-call budget instead. See `server/plugins/_publisher_ntfy/ntfy.py`.
  - `test/plugins/test_plugin_conventions.py` mechanically checks for the unguarded reuse pattern (AST-based, including the case where the loop calls a helper function that does the risky call) — run it after touching any plugin that makes network/subprocess calls in a loop.
- **`plugin_helper.Plugin_Object`**: `helpVal1-4` preserve a real `0`/`False` you pass explicitly (checked via `is not None`) — only an actually-omitted (`None`) value defaults to `""`; `watched1-4` and `ScanFields` values are likewise passed through untouched. Don't reintroduce a bare `x or ""` coercion here; it silently discards legitimate falsy values (this was a real, if narrowly-triggered, bug).
- A plugin's hardcoded Python fallback (`get_setting_value("X") or <literal>`) must match that setting's `config.json` `default_value` — `test_plugin_conventions.py` checks this too. `RUN` should default to `"disabled"` for every non-core plugin; description strings render directly in the Settings UI and should stay short (README is for implementation detail). The same file also enforces valid `config.json`, array/object defaults that parse, no apostrophes in setting `type` strings, own-setting keys that actually exist, `allow_raw_text` only on safe element types, and `scanSourcePlugin` mapped to the plugin's own `unique_prefix` (see below).
- Plugin unit tests that stub NetAlertX modules into `sys.modules` (so a script imports standalone outside the container) **must pop every stubbed name back out immediately after the one-time import** — otherwise the fake module leaks and shadows the real one for every other test file collected in the same pytest session, regardless of file/alphabetical order. See `test/plugins/test_ntfy_custom_headers.py` for the pattern, or `docs/PLUGINS_DEV.md` / the `testing-workflow` skill for the full writeup.

### Data contract (plugin → DB)

Plugins write pipe-delimited rows to `RESULT_FILE` (`/tmp/log/plugins/last_result.<PREFIX>.log`) via `plugin_helper.Plugin_Objects.add_object()`/`Plugin_Object`. `server/plugin.py` accepts exactly **9, 13 or 27 columns** per row (the optional groups are all-or-nothing):

- **9 mandatory**: `primaryId`, `secondaryId`, `dateTime`, `watched1-4`, `extra`, `foreignKey`.
- **13**: the 9 plus `helpVal1-4`.
- **27**: the 13 plus 14 dedicated scan fields, passed as `scan_fields=ScanFields(...)` (`presence`, `createsDevice`, `notificationMode`, `site`, `parentMAC`, `parentPort`, `vendor`, `name`, `type`, `ssid`, `vlan`, `lastConnection`, `lastQuery`, `syncHubNode`). Each lands in its own `scan*` column (e.g. `ssid` → `scanSSID`) instead of borrowing a `watched`/`helpVal` slot via `mapped_to_column`. An omitted value serializes as `"null"`, booleans as `"1"`/`"0"`; when both a dedicated value and a legacy `mapped_to_column` slot are declared, the dedicated one wins only when the row actually supplied it (not `"null"`) - a row that left the dedicated field unset falls back to the legacy value instead. If both are supplied and disagree, the dedicated value wins and a warning is logged once per plugin/column. **Exception:** if the dedicated definition itself declares a static `mapped_to_column_data.value`, that static value is used unconditionally for the scan column - it overrides whatever the row supplied and is never skipped in favor of the legacy value, since the row's own value for that column is never consulted at all in this case. Prefer dedicated fields for new plugins.

Contract rules that bite:
- Every mapped text field is run through `sanitize_plugin_text()` (strips `<`, `>`, control chars). A column can opt out with `allow_raw_text: true`, but only on `textarea_readonly` (CI-enforced); `foreignKey` and all scan fields are always sanitized. On write, `\r`, `\n` and `|` in values are replaced with spaces (`sanitize_plugin_result_value()`).
- A plugin mapped to `CurrentScan` must map `scanSourcePlugin` to its own `unique_prefix`.
- Always `normalize_mac()` MACs before adding them.

Full column spec, decision flowchart and validation rules: `docs/PLUGINS_DEV_DATA_CONTRACT.md`; sanitization and import-behavior columns: `docs/PLUGINS_DEV.md`.

### Skills

Procedural/how-to knowledge (running tests, resetting the DB, devcontainer management, PR analysis, etc.) lives in three mirrored trees: `.claude/skills/<name>/` (Claude Code's own), `.gemini/skills/<name>/` and `.github/skills/<name>/`. Many skills exist in all three, some in only two or one (see `.gemini/skills/skills-index/SKILL.md` for the map) — treat all as equally authoritative for the same procedure. The convention is "keep body content identical" (frontmatter `name`/`description` may differ). The `check-skill-pairs` CI job (`scripts/check_skill_pairs.py`, non-blocking) flags PRs that edit one member of a group without the others, and additionally fails on body drift for the groups the index declares identical — a few skills are intentionally different in depth, so check the index before "fixing" a mismatch. If you edit one side, update the others.

Other mirror/consistency CI jobs in `code-checks.yml`: `check-dependency-mirroring` (`scripts/check_dependency_mirroring.py` — `Dockerfile`/`Dockerfile.debian` and the `requirements.txt` copies must stay in step) and `check-devcontainer-dockerfile` (the devcontainer Dockerfile is generated by `.devcontainer/scripts/generate-configs.sh`; regenerate it rather than hand-editing).

## Code conventions

- **Before calling any implementation task done (not just a PR-comment reply - any bug fix, feature, or refactor), review it against all five dimensions, not just the one the task was framed around - and scale who does the review to the size of the change.** (1) Parity - only when replacing existing behavior (a port, refactor, migration): does every contract the old code honored, including edge cases and persisted state, still hold. (2) Settings - only when the change reads a setting: honor its real definition (type, enum or freeform, default), not a hardcoded subset. (3) DRY - search before you build; for a dedicated pass use the `dry-review` skill. (4) Code standards - this file's conventions plus the domain skills for the files touched, including: correctness with the edge cases the request didn't mention; performance at scale (does a device/object-scale collection or table still hold at 10,000+ devices / tens of thousands of rows, not just the 2-3 items in a quick test); UX/translation (any new user-facing string goes through `getString()`/`lang()` + `en_us.json`, not a literal; any new UI state gets a loading/stale/error treatment rather than silent omission); architecture/placement (right layer - DB access only through `db_helper.py`/models, no new PHP backend logic, no duplicate top-level UI surface for data an existing tab already owns). (5) Readability - no nested ternaries, named intermediates or small helpers over dense blocks, functions doing one job; a passing test suite never catches this one. A real case: a session fixing correctness bugs in `process_plugin_events()` (`server/plugin.py`) across several turns never checked it against the performance lens, even though this project's own skills (`prd-writing` step 10, `scan-pipeline` point 3) already document the exact scale that made its four `any()`/nested-loop passes a real O(N×M) cost - the lens existed, it just wasn't invoked because the task in front of the reviewer was already correctness-flavored.
  - **Small change:** you self-check all five.
  - **Non-trivial PR, or anything touching scale, auth or schema:** one fresh subagent that did not write the code reviews it. Name the skills/files it must read first - a subagent doesn't inherit yours. `/code-review ultra` runs a real multi-agent pass.
  - **Migration unit or ported page:** the full per-dimension passes in the `phased-migration` skill (item 10) - one fresh subagent per dimension, results recorded as `Y`/`F`/`-` in a grid.
  - **At every tier:** a dimension that wasn't checked is `-`, not `Y` - say which ones when calling the work done.
  - **Record it in the PR description, for every PR, as a "Review" section** (under the PR, not per commit - a commit is a step, the PR is the unit that gets reviewed and merged; if the repo squash-merges, the PR body is what survives). A single-commit change with no PR gets the same table, or a one-line `Review: Y Y Y Y -` equivalent, in the commit message. Add a short note for every `F` (what was found) and `-` (why not checked). `n/a` marks a dimension that doesn't apply (no setting read, nothing replaced). Sample:

    | Dimension      | Result | Notes |
    |----------------|--------|-------|
    | Parity         | n/a    | New endpoint, nothing replaced |
    | Settings       | n/a    | Reads no settings |
    | DRY            | F      | Duplicated MAC regex in `foo.py`; now uses `is_mac()` |
    | Code standards | Y      | Perf checked at 10k devices; strings via `getString()` |
    | Readability    | -      | Not checked - author-only review, no fresh agent run |

    Legend: `Y` checked, clean | `F` found an issue, fixed, re-verified | `-` not checked | `n/a` doesn't apply. Say who reviewed (self / fresh subagent / `/code-review ultra`).
- **No broad/"global" try/except that can silently mask an error.** A retry or recovery block must: (1) catch the narrowest exception type the actual failure can raise, never a bare `except:`/`except Exception:`; (2) check a specific predicate before treating it as recoverable, not "any instance of this type is fine" (e.g. `db/retry.py`'s `is_transient_lock_error()` — only the retryable BUSY-family SQLite codes, not every `OperationalError`); (3) log every retry attempt, never swallow silently; (4) have a bounded attempt count that re-raises for real once exhausted — never retry forever. A handler that catches broadly "just in case" turns a bug that would fail loudly and immediately into one that fails later, more rarely, and with far less context — exactly the kind of thing that costs hours of log-archaeology to diagnose instead of one visible stack trace. See `server/__main__.py`'s two retry blocks (the main-loop catch-and-continue, and the startup `db.initDB()` retry) and `server/db/retry.py` for the pattern to copy. A one-shot "this specific side-effect is optional" catch (no loop, no predicate, no retry) is a distinct, narrower case than the retry/recovery pattern above — e.g. `server/logger.py`'s `file_print()` swallows `BrokenPipeError` specifically (stdout's reader going away mid-run) because an optional stdout echo is unconditionally safe to drop; it's still scoped to the single exception type that's actually safe to ignore, never a bare `except:`.
- DB columns are camelCase, never snake_case (`deviceInstanceId`, not `device_instance_id`).
- Every `subprocess` call needs an explicit timeout; a nested subprocess call needs its own — an outer timeout doesn't propagate.
- Always run MACs through `normalize_mac()` (`plugin_helper.py`) before writing to DB; MAC literals in tests must be lowercase.
- No inline imports — everything at module top level.
- No unnecessary inline `style="..."` attributes in `front/` markup. A static value (the same on every render) belongs in `front/css/app.css` as a rule keyed to the element's id/class, not scattered across inline attributes that bypass dark-mode/responsive theming conventions. Only a genuinely dynamic/computed value (e.g. a JS-measured offset set at render time) belongs inline.
- Reuse `test/db_test_helpers.py` for DB mocks/fixtures in tests rather than redefining `DummyDB`/`make_db` locally.
- Keep files under ~500 lines; split rather than grow.
- Every Python function/method gets a succinct docstring describing its current use and behavior — one or two sentences, not a changelog of what changed or why (that belongs in the commit/PR, not the docstring). Same rule for JS: a JSDoc `/** ... */` block, not a plain `//` line above the function. Whenever you touch a function that only has a plain description comment (Python or JS), convert it to a proper docstring as part of that edit rather than leaving the old style next to new code.
- Never add a new `Story N (kebab-case-name)` or numbered `decision N` label in a code comment pointing into a phased migration's epic doc (see `prd-writing` skill) — like a literal PRD path, it only resolves inside the gitignored `PRDs/` tree and rots the moment that's gone. Whenever you touch a function/block that already carries one of these labels, strip it as part of that edit — restating the reasoning inline first if the surrounding comment doesn't already — rather than leaving the stale label next to new code, same as the docstring-conversion rule above. This is opportunistic, not a mandate to go sweep existing instances you haven't otherwise touched.
- Before adding a new key to `front/php/templates/language/en_us.json`, search it for an existing key with the same text/purpose and reuse it - prefer generic `Gen_*` keys over page-scoped names for genuinely generic UI text (e.g. `Gen_Prev`/`Gen_Next`, not `Presence_Page_Prev`). Only the English file needs a real translation; other locales fall back to it automatically at runtime for a key they don't have. After adding or changing any key in `en_us.json`, run `python3 front/php/templates/language/merge_translations.py` (plain stdlib, no deps) - it re-sorts `en_us.json` alphabetically and propagates the new key into every other locale file with an empty placeholder value, so translators see what needs translating. Skipping this leaves the other 23 locale files out of sync with `en_us.json`'s key set.
- A filterable Devices-table column is added in one place: `DEVICE_FILTER_COLUMNS` (`server/db/device_filter_columns.py`), which generates both `sql_devices_filters` (`server/const.py`) and (after running `python3 server/db/sync_device_filter_columns_config.py`) `server/plugins/ui_settings/config.json`'s `columns_filters.options[]`. Never hand-edit either generated side directly - `test/db/test_device_filter_columns.py`'s drift guard fails if the registry and `config.json` disagree. This is for the *filterable*-columns list only; the separate *displayable*-columns list (`device_columns.options[]`, `front/js/device-columns.js`) is untouched by this mechanism.
- **Search before you build.** Before writing a new check/condition/helper for something (an "is X true" computation, a UI state signal, a utility), search the codebase for an existing implementation of the same or similar logic first - the same file (read the whole file, not just the section being edited), a sibling page, the Python backend. If one exists, extract it into a shared function and call it from the new site; don't write a parallel implementation planning to deduplicate later. A real case: a new frontend indicator needed to know "is the backend still applying a settings change" - that exact check already existed inline in `settings.php`'s own polling loop (`handleLoadingDialog()`), found only after two rounds of reinventing it elsewhere (a cookie-based guess, then a duplicate PHP endpoint) instead of reading the rest of the file first.
- **Regex literals for a commonly-validated shape (MAC address, IP address, email, etc.) are "search before you build" too, and need the same guard in PR review and bug fixes, not just new features.** A hand-retyped regex is easy to get *plausibly* equivalent but subtly wrong without anyone noticing by eye - grep for the shape first (e.g. `grep -rn "0-9A-Fa-f\]{2}\|0-9a-f\]{2}" server/` for a MAC pattern) and reuse/extend the existing one instead of writing a parallel copy. A real case: a MAC-address regex existed independently in 8 files across the backend - six of them picked each byte-pair's `[:-]` separator independently, silently accepting a malformed mixed-separator string like `"aa:bb-cc:dd-ee:ff"`, while the one correct copy (`plugin_helper.py`'s `is_mac()`) used a backreference to require the same separator throughout. Nobody introduced that bug on purpose; it's what happens when the same rule gets rewritten by hand six times.
- **A dismissive rationalization in a comment, PR description, or PRD ("legacy-only sugar," "cosmetic," "not needed here," "doesn't matter") is a claim about the real thing it describes, not a fact - verify it against that real thing (the setting's actual definition/type/constraints, the data it would see in production) before calling the task done, in PR review and bug fixes as much as when drafting a design.** Checking it against how the behavior *reads* is not the same as checking it against what it actually does. A real case: a React port of a page-size dropdown skipped a legacy dynamic-menu-insert mechanism with the comment "legacy-only UI sugar, not needed here," reasoned from what the mechanism looked like (a cosmetic menu convenience) rather than from the underlying setting's real definition (`config.json`'s `dataType: "integer"`, no enum - a genuinely freeform admin-configurable value) - so any configured default outside a hardcoded base list silently vanished from the new UI's dropdown. Neither the implementer nor an independent review pass caught it, because grepping the setting's own config for its real constraints wasn't on either checklist; it surfaced only when asked a specific, pointed question instead of accepting the comment's own prose. Before calling a task done, grep the touched files/PRD for this language (`not needed|legacy-only|sugar|cosmetic|doesn.t matter|not required|not necessary`) and check each hit against its real source, not just against the sentence making the claim.
- **Before proposing a new top-level UI surface (tab, page, nav entry), check whether an existing one already owns the same underlying data and shell and would be better served by a mode/view toggle inside it.** This is "search before you build" one level up - not "does this logic exist" but "does a container for this already exist, just grouped differently." A real case: a new field-pivoted view of `Plugins_Objects` was designed as its own new device-details tab, even after explicitly noting it was "the exact same pattern as the existing Plugins tab, just re-pivoted by field instead of plugin" - the structural-identity observation was made but not followed to its conclusion, because every other tab on that page is single-purpose with no internal mode switch, and that precedent was pattern-matched by default instead of questioned. Caught only when prompted to reconsider; the fix was a `[ Plugin View | Field View ]` toggle inside the existing tab, not a new one beside it. Don't wait to be asked - when a new view's data source and shell both match an existing surface, ask whether it's a second view of that surface before scaffolding a new one.
- **No new PHP backend logic.** `front/` is being migrated away from PHP, so never add a new PHP endpoint or new server-side computation inside an existing PHP file. If a feature needs backend state or computation, add it to the Python server and expose it to the frontend through an existing read path (`app_state.json` via `query_json.php`, `table_settings.json`, a REST/GraphQL endpoint) - never re-derive logic in PHP that the Python side already knows or could easily expose. Editing existing PHP page logic (templating, bug fixes) is fine; this is about not growing the PHP surface area.
- **A stateful UI feature (survives a reload, coordinates across tabs, reacts to a backend push) is a cross-cutting mechanism, not "just a UI feature."** Treat it like one before writing code: trace every existing consumer of the data it needs (e.g. everything that already reads `app_state.json`), not just the one file being edited. The visible surface looking small (a badge, an icon) says nothing about whether the state-propagation mechanism underneath already exists elsewhere.
- **Most of `front/` has no JS/PHP test harness - simulate before asking for a live test, every time, not after a live test fails.** Write a disposable Node/PHP script that runs the actual function(s) against realistic inputs (including inputs crossing from a different file than the one being edited) before calling a change ready to test. A diff review misses things a five-second script run catches - a renamed parameter still referenced by its old name, an ordering assumption that's wrong once two async steps are both in play. A few pages *do* have a real regression harness now though - `test/ui/*.cjs` (e.g. `test_device_details_initialization.cjs`, `test_network_topology.cjs`) load the actual inline `<script>` from a `.php` page into a Node `vm` context with a hand-built stub for every global it depends on (`getSetting`, `getApiBase`, `isFakeMac`, ...). Before editing a page, check `test/ui/` for a same-named `.cjs` file - if one exists and your change adds a call to a new global (e.g. `getString()`), the harness's stub object won't have it and the real function will throw `ReferenceError` the moment that code path runs. Add the missing stub to every VM context in that file (there can be more than one `createPage()`-style context builder) before calling the change done, not after the test run reports the crash.
- **Bug and security fixes are test-first: write the failing test, run it and see it fail on the unfixed code, then fix.** Don't edit source and add tests afterward.
- **Each user-editable config file has exactly one writer, and it must be CSRF-protected.** Read-only endpoints stay GET-only; never add a second write path. `requireCsrfToken()` reads `$_POST['csrf_token']`, so a raw-JSON-body endpoint cannot use it as-is. Loaders of user-editable JSON must tolerate a wrong top-level type and non-object entries rather than crash.
- **Every PHP `session_start()` must be preceded by `session_set_cookie_params(['samesite' => 'Lax', 'httponly' => true])`.** A static test checks the known session-starting files, so add any new one to its list.
