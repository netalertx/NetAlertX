---
name: netalertx-plugin-run-development
description: Create and run NetAlertX plugins. Use this when asked to create plugin, run plugin, test plugin, plugin development, or execute plugin script.
---

# Plugin Development

## Expected Workflow

1. Read this skill and `docs/PLUGINS_DEV.md` for full context.
2. Find or create the plugin in `server/plugins/<code_name>/`.
3. Read the plugin's `config.json` and script to understand its functionality and settings.
4. Run: `python3 server/plugins/<code_name>/script.py`
5. Retrieve the result from `/tmp/log/plugins/last_result.<PREF>.log` quickly - the backend processes and deletes it almost immediately.

## Plugin Structure

```text
server/plugins/<code_name>/
├── config.json      # Manifest: settings, data contract, DB column mapping
├── script.py         # Main script (or equivalent, depending on data_source)
└── README.md         # Setup/usage docs
```

- `code_name` must match the folder name.
- `unique_prefix` drives every setting key and filename (e.g. `ARPSCAN` → `ARPSCAN_RUN`, `last_result.ARPSCAN.log`). Uppercase letters only, no underscores/numbers, must be unique across all plugins.
- Ensure `sys.path` includes `/app/server/plugins` and `/app/server` (as in `server/plugins/__template/rename_me.py`).

## Settings Pattern

- `<PREF>_RUN`: execution phase (see below). Should default to `"disabled"` for any non-core plugin.
- `<PREF>_RUN_SCHD`: cron-like schedule - check a similar existing plugin for precedent (e.g. `pihole_api_scan` uses `*/5 * * * *`) rather than inventing a new cadence.
- `<PREF>_CMD`: script path.
- `<PREF>_RUN_TIMEOUT`: timeout in seconds - **enforced by the core plugin runner as the whole script's kill-timeout** (`server/plugin.py` passes it straight to `subprocess(..., timeout=...)`). Not a safe per-HTTP-call timeout - don't reuse it for individual network calls in a loop, or one slow call can burn the whole budget and get the process killed before it writes its result file. Two correct alternatives: `config.json`'s `"timeoutMultiplier": true` on a `params[]` entry for a config-declared, known-length loop (see `arp_scan`); `plugin_helper.per_item_timeout()` for a runtime-variable-length loop (see the `_publisher_*` plugins) - note this only bounds any *one* call, not the loop's total time: if every item legitimately uses its full per-item share, the sum can still approach the whole `RUN_TIMEOUT` budget with nothing left to write the result file. Pair it with an overall elapsed-time check (e.g. break out of the loop once remaining budget drops below what the result-file write needs) rather than treating `per_item_timeout()` alone as sufficient.
- **Any plugin calling `subprocess.check_output()`/`run()` with its own `timeout=` must catch `subprocess.TimeoutExpired` explicitly, as its own case alongside `CalledProcessError` (they're siblings, not a subclass relationship) - log and continue/return empty, don't let it propagate uncaught and crash the whole script.** See `nmap_dev_scan/nmap_dev.py`'s `execute_scan_on_interface()` or `nslookup_scan/nslookup.py` for the pattern.
- **Never prefix a scanner command with `sudo`.** The image already grants `cap_net_raw`/`cap_net_admin` via `setcap +eip` directly on `nmap`, `arp-scan`, `nbtscan`, `iw`, and `traceroute` - `sudo` is not needed (nmap specifically also needs its own `--privileged` flag to actually use those capabilities as non-root; see `NMAPDEV_ARGS`'s default). Adding `sudo` anyway makes the real scanner `sudo`'s child rather than this script's own direct child, and that distinction matters for exactly one of this plugin's two timeout layers: the core runner's outer `RUN_TIMEOUT` kill (`server/plugin.py`) always signals the whole script process regardless of `sudo`, so it isn't affected either way. The script's own *inner* per-call timeout (whatever `subprocess.check_output(..., timeout=...)` call the script itself makes) only signals *its* direct child on timeout - with `sudo` present, that's `sudo`, leaving the real scanner orphaned and holding the output pipe open; without it, the scanner itself is correctly terminated. Removing `sudo` fixes that inner path, not the outer one - a scanner still mid-call when the outer `RUN_TIMEOUT` fires can still be orphaned (SIGKILL on a parent doesn't touch its children), so the plugin's own loop should still track per-call failures and avoid reporting a partial/incomplete scan as a clean "nothing found" (see the next bullet). `sudo` can also independently fail to even initialize in some host environments (e.g. a data directory on a filesystem that doesn't preserve Unix permissions, making `/etc/sudoers` look world-writable) for reasons that have nothing to do with the plugin itself.
- **A per-call timeout/error inside a scan loop is not the same as "this item legitimately has nothing to report," but don't conflate "some items failed" with "everything failed" either.** `server/plugin.py`'s own `_trusted_script_sql_params()` is all-or-nothing: if the script exits non-zero, *every* local row from this run gets discarded, not just the failed item's - so exiting non-zero on any single item's failure throws away the real data the *successful* items collected too, which is worse than today's baseline (an item that silently returns `""` on failure only loses that one item's devices this cycle, not the whole run's). Track success/failure per item and only treat the run as fully untrusted when *every* item failed: `sys.exit(1)` (see `nmap_scan/script.py` for the exit-code pattern) **without** calling `write_result_file()` first - leave the last known-good file in place, since `server/plugins/sync/sync.py` forwards whatever's on disk to the hub with no awareness of this script's exit code, and overwriting a real result with an empty one on total failure would make a hub trust a false "found nothing" snapshot. On a *partial* failure (at least one item succeeded), still log it loudly for visibility, but keep exiting 0 and write the real partial data - see `nmap_dev_scan/nmap_dev.py`'s `execute_scan()`/`main()` for the full pattern (`any_failed` for logging, `all_failed` for the exit/write decision).
- `<PREF>_WATCH`: columns to watch for changes.
- `<PREF>_IMPORT_ON`: optional - gates whether this run's rows get promoted into `CurrentScan` (only relevant if `mapped_to_table: "CurrentScan"`). See `docs/PLUGINS_IMPORT_BEHAVIOR.md` for the related per-row `scanCreatesDevice`/`scanNotificationMode`/`scanPresence` columns.
- **`dataType` and `default_value` must agree.** `dataType: "array"`/`"object"` needs a real JSON literal for `default_value` (`'["default"]'`), not a bare string (`"default"`). `setting_value_to_python_type()` (`server/helper.py`) `json.loads()`s the default at runtime; a bare string fails silently - logged, and `[]` is returned instead of your default (e.g. `devParentRelType`, `UI_theme`, `UI_TOPOLOGY_ORDER`). If `elementOptions` already sets `multiple`/`orderable: "false"`, the setting is scalar - use `dataType: "string"` instead.
- Every literal `get_setting_value('<PREFIX>_X')` call in a plugin's own scripts must name a setting that plugin's `config.json` actually defines - an unrecognized key silently returns `''` rather than erroring, so a typo'd or renamed setting is easy to miss by eye.
- **Never use an apostrophe inside a setting's `type` object - including a nested popup-form field's `name`/`description`, which lives inside the parent array setting's own `type`.** `generateFormHtml()` (`front/js/settings_utils.js`) renders every setting by `JSON.stringify()`-ing its `type` object and running the result through `processQuotes()` (`front/js/common.js`) before `JSON.parse()`. `processQuotes()` exists to support Python-style `'list'` literals elsewhere, so it blindly pairs up and converts every single quote in the string to a double quote - a plain English contraction like "site's" corrupts the JSON exactly as badly as an intentionally quoted phrase, and breaks that setting's entire render. This shipped for real: `unifi_api_import`'s `UNIFIAPI_sites` setting stopped loading entirely because a popup-form field's description contained "site's", "plugin's", and a quoted `'Down Reconnected'`. `test_no_apostrophe_inside_setting_type` (`test/plugins/test_plugin_conventions.py`) checks every setting's `type` object for this mechanically.

## Data Contract

```python
from plugin_helper import Plugin_Objects

plugin_objects = Plugin_Objects(RESULT_FILE)
plugin_objects.add_object(...)       # once per discovered item
plugin_objects.write_result_file()   # exactly once, at the end
```

Full column spec: `docs/PLUGINS_DEV_DATA_CONTRACT.md`. Note `helpVal1-4`/`watchedValue1-4` both preserve a real `0`/`False` you pass explicitly - only an omitted (`None`) value defaults to `""`.

A result line is **9, 13, 27 or 31 columns** - any other count is rejected (the same applies to `app-db-query` / `sqlite-db-query` rows). 13 adds `helpVal1-4`; 27 also adds fourteen dedicated scan fields (`presence`, `createsDevice`, `notificationMode`, `site`, `parentMAC`, `parentPort`, `vendor`, `name`, `type`, `ssid`, `vlan`, `lastConnection`, `lastQuery`, `syncHubNode`) and 31 four creation-time flags (`favorite`, `staticIP`, `isNew`, `isArchived` - applied only when the device is first created, `null` = use the `NEWDEV_*` setting), passed as `add_object(..., scan_fields=ScanFields(name=..., vendor=...))` (`from plugin_helper import ScanFields`). Optional columns are all-or-nothing per group; the wire value `"null"` is a reserved sentinel meaning "not supplied".

- **Recommended pattern:** to feed `CurrentScan`, populate the dedicated field and declare its `scan*` column (`scanName`, `scanPresence`, ...) in `database_column_definitions` - the column name is the Plugins_* / GraphQL column, no `mapped_to_column` needed, and `"show": true` displays it in the Plugin View. Use `watchedValue1-4` (additionally) only for values that should drive change detection/notifications. `helpVal1-4` + `mapped_to_column` is the legacy mapping and still works.
- If a dedicated field and a legacy slot both feed the same `CurrentScan` column, the dedicated value wins for rows that supply it (not `"null"`), with a once-per-run warning when they disagree.
- A row that leaves `presence` / `createsDevice` / `notificationMode` unset gets the `CurrentScan` default (1 / 1 / `normal`) - see `docs/PLUGINS_IMPORT_BEHAVIOR.md`.
- Any new count/shape assumption (a place that checks column counts or reads event tuples) must handle all four: `_query_row_to_event_params()` and the script path in `server/plugin.py`, and `plugin_object_class` (19 base values + 18 scan values).

Every mapped field (`objectPrimaryId`/`objectSecondaryId`/`watchedValue1-4`/`extra`/`helpVal1-4`) is HTML/control-char-stripped by default before it's persisted: plugin output is untrusted (network responses, device-reported names, etc.). `foreignKey` and all fourteen dedicated scan fields (including the two boolean-shaped ones, `presence`/`createsDevice`) are always sanitized too, unconditionally - none of them has an `allow_raw_text`-capable config entry to opt out with. Only opt a legacy column out (`"allow_raw_text": true`) if it's a display-only type (`textarea_readonly`); see `docs/PLUGINS_DEV.md#field-sanitization`.

## Execution Phases

| Phase | Trigger |
|-------|---------|
| `once` | Once at startup |
| `schedule` | On cron schedule |
| `always_after_scan` | After every scan |
| `before_name_updates` | Before name resolution |
| `on_new_device` | When new device detected |
| `on_notification` | When notification triggered |

## `all_plugins` Lifecycle - Cache Hot-Path Derivations by Identity

`all_plugins` (every plugin's parsed `config.json`) is loaded once, in `initialise.py`'s `get_plugins_configs()` call, and reused as the same list object everywhere after that until an actual config reload replaces it. `update_api()` (`server/api.py`), which receives `all_plugins` as a parameter, runs far more often than that - on every scan cycle and every plugin completion (`server/__main__.py`, `server/plugin.py`), not just on reload.

Any function deriving something from `all_plugins` that gets called from a hot path like `update_api()` should cache its result, not recompute on every call - the input is almost always the same object even though the call site fires constantly. `server/db/plugin_field_views.py`'s `get_all_device_field_views()` is the pattern: retain a reference to the last-seen `all_plugins` list and compare it to the current one with `is`, recomputing only when a genuinely new object (an actual reload) appears. Don't key the cache by `id(all_plugins)` alone - once the old list is garbage collected, Python can reuse that id for an unrelated object, which would wrongly serve a stale cached result for what is actually a new reload.

## Plugin Formats

| Format | Purpose | Phase |
|--------|---------|-------|
| publisher | Send notifications | `on_notification` |
| dev scanner | Create/manage devices | `schedule` |
| name discovery | Discover device names | `before_name_updates` |
| importer | Import from services | `schedule` |
| system | Core functionality | `schedule` |

## Before Opening a PR

Check the plugin against the [Conventions Checklist](../../../docs/PLUGINS_DEV.md#conventions-checklist) - `RUN` default, schedule precedent, `RUN_TIMEOUT` semantics, reusing core settings instead of duplicating them, description length (renders in the Settings UI - keep it short), the multi-instance settings pattern (nested array + popup-form, see `rest_import`, not a hardcoded "primary"/"secondary" pair), `allow_raw_text` restricted to display-only column types, and `scanSourcePlugin`'s static value matching `unique_prefix` exactly. Most plugin PR review comments trace back to one of these, and `test/plugins/test_plugin_conventions.py` mechanically enforces the RUN-default, description-length, hardcoded-default-drift, RUN_TIMEOUT-reuse-in-loop, allow_raw_text-type-restriction, scanSourcePlugin-value-mismatch, and unknown-setting-key items, plus checks that an array/object `default_value` at least *parses* as JSON (it does not check the parsed value's type actually matches `dataType`) - run it after touching a plugin.

If the plugin needs a new system package or Python dependency, mirroring it into the root `Dockerfile`/`requirements.txt` alone is not enough: see the Conventions Checklist's build-target-mirroring bullet for `.devcontainer/Dockerfile` (regenerate via `.devcontainer/scripts/generate-configs.sh`, don't hand-edit it), `Dockerfile.debian`, and `install/ubuntu24`/`install/proxmox`'s own `requirements.txt` files.

## Starting Point

Copy `server/plugins/__template/` and customize. Read `docs/PLUGINS_DEV.md` for the full development guide.
