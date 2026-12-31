---
name: settings-management
description: Best practices for creating and maintaining NetAlertX settings (config.json), including UI, validation, localization, runtime behavior, and implementation consistency.
---

# NetAlertX Settings Development

This skill defines the conventions and best practices for adding or modifying settings in NetAlertX.

The goal is for every setting to be:

- Declarative
- Self-documenting
- Automatically rendered by the Settings UI
- Fully localized
- Backwards compatible
- Easy to maintain

---

## Quick Reference

**Read a setting (backend):**
```python
from helper import get_setting_value
value = get_setting_value('SETTING_NAME')
```
Never hand-roll your own `app.conf` parsing. Always use `get_setting_value()` — except for a setting whose change must take effect on the very next request, not whenever the next `importConfigs()` cycle runs (see §15).

**Read a setting (frontend):**
```javascript
getSetting("SETTING_NAME")
```

**Add a core setting** — use `ccd()` in `server/initialise.py`:
```python
conf.DEEP_SLEEP = ccd(
    "DEEP_SLEEP",
    False,
    c_d,
    "Deep Sleep",
    """{"dataType": "boolean","elements": [{"elementType": "input","elementOptions": [{ "type": "checkbox" }],"transformers": []}]}""",
    "[]",
    "General",
)
```
(`key, default, config_dir, name, inputtype, options, group`, plus optional `events`/`desc`/... — see `ccd()`'s own signature in `server/initialise.py`.)

**Add a plugin setting** — define in the plugin's `config.json` under the `settings` key.

| File | Purpose |
|------|---------|
| `/data/config/app.conf` | Runtime config (source of truth) |
| `back/app.conf` | Default config (template) |

Use `APP_CONF_OVERRIDE` for settings that must be set before startup. It's applied in memory on every `importConfigs()` cycle and always wins over `app.conf` — but is never written back into the file, so a direct `app.conf` read has no way to see it (see §15's exception).

---

# 1. Follow existing patterns

Before creating a new setting:

- Search for similar settings.
- Reuse existing naming conventions.
- Reuse existing setting types.
- Reuse existing validation patterns.
- Follow the style already used by similar plugins.

Avoid introducing new setting types unless absolutely necessary.

---

# 2. Setting naming

Setting keys use uppercase snake case.

Good:

```text
UI_DEV_SECTIONS
SCAN_INTERVAL
MQTT_HOST
```

Avoid:

```text
uiDevSections
scanInterval
ScanInterval
```

Names should clearly describe the purpose.

---

# 3. Categories

Place settings into the most appropriate category.

Keep related settings together.

Avoid creating new categories unless there is a clear need.

---

# 4. Choose the correct type

Use the simplest type that correctly models the value.

Common types include:

- string
- integer
- float
- boolean
- password
- select
- array
- textarea

Avoid encoding structured JSON inside string settings.

---

# 5. Validation

Always define validation whenever appropriate.

Examples include:

- minimum values
- maximum values
- regex validation
- allowed options

Reject invalid configuration rather than silently accepting it.

---

# 6. Defaults

Provide sensible defaults that work for a fresh installation.

Avoid defaults that require external services or additional configuration.

A default value should exist in exactly one place.

Use the `default_value` defined in `config.json`.

Do not duplicate the same default value elsewhere in Python or JavaScript.

---

# 7. Names and descriptions

Setting names should be concise.

Examples:

- Scan interval
- MQTT Host
- Hide device sections

Descriptions should explain:

- what the setting does
- when it should be used
- important side effects

Avoid implementation details.

Good:

> Interval between network scans in seconds.

Bad:

> Calls scheduler.py every X seconds.

---

# 8. Boolean settings

Boolean settings should read naturally.

Prefer verbs such as:

- Enable
- Disable
- Require
- Allow
- Ignore
- Show
- Hide

Examples:

- Enable MQTT
- Require NICs Online
- Hide Offline Devices

---

# 9. Select settings

When users must choose from predefined values, use a select setting.

Never require users to remember internal values.

Each option should have a meaningful label.

---

# 10. Array settings

Use arrays only when multiple independent values are expected.

Examples:

- ignored MAC addresses
- subnet lists
- plugin lists

---

# 11. Localization

Every setting must have localized language strings.

If the language strings are **not** defined directly inside `config.json`, they must exist in `en_us.json`.

For example, for:

```text
UI_DEV_SECTIONS
```

add:

```json
"UI_DEV_SECTIONS_name": "Hide device sections",
"UI_DEV_SECTIONS_description": "Select which UI elements to hide on the Devices page."
```

When using external language files, `config.json` must reference:

```json
"name": [
  {
    "string": "_GLOBAL_LANG_FILES_"
  }
]
```

This tells NetAlertX to resolve the display name from the language files.

---

# 12. Source of truth

`app.conf` is the source of truth.

Keep the following in mind:

- User-defined values always come from `app.conf`.
- Default values from `config.json` are only used when the setting is missing from `app.conf`.
- This applies to the fresh-read helpers (§15) too, with one precedence layer ahead of it: an `APP_CONF_OVERRIDE` entry for the key still wins outright, same as when the key is present in `app.conf` (see §15's own override gotcha). Only once that's ruled out does a key absent from a successfully-read `app.conf` resolve straight to its registered `config.json` default, regardless of `fallback_to_cache` - never to `get_setting_value()`/`conf.mySettings`/`get_setting()`, all three of which can still hold a value stale from *before* an operator removed the key's line (`conf.mySettings` and `get_setting()`'s `table_settings.json` export are both rebuilt by the same once-per-main-loop-cycle `ccd()` import, so neither is any fresher than the other for this case). Only a failed read of the file itself (not a missing key within it) is what `fallback_to_cache=False` gates, returning `None` for that key instead.
- Never assume settings are permanently stored in the database.

---

# 13. Plugin-first settings

Whenever possible, define new settings inside a plugin's `config.json`.

Avoid adding hardcoded application settings unless there is a compelling architectural reason.

Plugin settings are the preferred and future-proof approach.

---

# 14. Runtime lifecycle

Understand how settings flow through the application.

```text
config.json
        │
        │ default values
        ▼
app.conf (source of truth)
        │
        ▼
Settings database table
        │
        ▼
table_settings.json API
        │
        ▼
Frontend (getSetting())
```

The database and API are runtime representations only.

They are regenerated from `app.conf` during initialization.

---

# 15. Access

Code should never hand-roll its own `app.conf` parsing.

In the Frontend, always retrieve settings through:

```javascript
getSetting("SETTING_NAME")
```

And in the backend, always retrieve settings through:

```python
get_setting_value("SETTING_NAME")
```

This guarantees the value comes from the generated settings API.

**Exception — a setting where staleness is a real vulnerability, not just a UX delay** (password protection, LDAP toggles, CORS allowlists, anything gating who gets in): `get_setting_value(key, use_cache=False)` does **not** make the read instantly reflect a just-saved `app.conf` change. `use_cache=False` only skips `SETTINGS_SECONDARYCACHE`, a thin layer in front of `conf.mySettings`, itself a process-wide snapshot refreshed only by the main loop's own periodic `importConfigs()` cycle - confirmed live to lag a just-saved change by *minutes* under real load.

For those settings, use `get_setting_value_fresh(key, default="", use_cache=True)` / `get_setting_values_fresh(keys, defaults=None, use_cache=True, fallback_to_cache=True)` (`server/helper.py`) instead - these read `app.conf` directly (no cache of its own). An `APP_CONF_OVERRIDE` entry for the key wins outright even when the key is absent from `app.conf` (checked first, before the absent-key case below - see the second gotcha). Only once that's ruled out does a key absent from a *successfully*-read file - whether never written (e.g. `LDAP_enabled`/`SETPWD_enable_password` on a fresh install, since `back/app.conf`'s own template ships with neither line at all) or just removed by an operator - always resolve straight to its registered default (`_registered_default_value()`, which reads the owning plugin's `config.json` directly via `get_plugins_configs()`), regardless of `fallback_to_cache`. It deliberately never falls back to `get_setting_value()` *or* `get_setting()` for this case: `get_setting_value()` checks `conf.mySettings` before its own `get_setting()` fallback, and `get_setting()`'s own `table_settings.json` export is written by the exact same `ccd()` import cycle that rebuilds `conf.mySettings` - so `get_setting()["setValue"]` is the last *imported* value, not the registered default, and carries the identical one-cycle staleness. For a key just removed, both can still hold the stale pre-removal value well after a fresh direct read already confirmed the key is gone; reading `config.json` is the only source with no import-cycle dependency at all. `fallback_to_cache=False` instead governs the one case that genuinely is a staleness risk: the read of the file itself failing outright (mid-rewrite truncation, a malformed file) - there it returns `None` per key instead of a possibly-pre-save cached guess. Use `fallback_to_cache=False` for a security-critical comparison where that guess would be actively misleading (e.g. validating a session's policy fingerprint against the *current* policy - see `server/auth/session.py`'s `_policy_fingerprint_or_none()`). Two gotchas:

- **One decision depending on more than one such setting must use the batch form**, not two separate single-key calls - two independent reads straddling a settings save is a TOCTOU gap (each can see a different side of the save, combining old-plus-new into an answer neither the pre- nor post-save configuration would give). `get_setting_values_fresh()` takes one `app.conf` snapshot for the whole batch.
- **`APP_CONF_OVERRIDE`/`app_conf_override.json` is never written back into `app.conf`** - `importConfigs()`'s own `ccd()` calls apply it in memory, always winning over the file, but a direct `app.conf` read can't see that on its own. Both fresh-read helpers already check the override file first; don't reimplement a parallel direct-read path that skips it. The dedicated `CORS_ORIGINS` environment variable is a *separate* mechanism the fresh-read helpers do **not** check themselves - `cors_utils.py` calls its own `cors_origins_from_env()` first and only falls through to a fresh-read helper when that env var isn't set; don't assume the fresh-read helpers alone give you the env var's value.

---

# 16. Metadata

Each setting automatically has a corresponding `__metadata` entry generated in `app.conf`.

Do not manually create or modify metadata entries unless working on the settings framework itself.

---

# 17. Backend

Backend code should:

- use the existing configuration helpers
- avoid duplicated parsing logic
- gracefully handle missing values
- avoid hardcoded defaults

---

# 18. Frontend

A correctly defined setting should render automatically in the existing Settings UI.

Avoid writing custom JavaScript unless absolutely necessary.

---

# 19. Prefer configuration over code

If a behaviour can reasonably be controlled through an existing setting type (boolean, select, integer, array, etc.), introduce a setting instead of hardcoding special-case logic.

Configuration is preferred over implementation-specific behaviour whenever practical.

---

# 20. Backwards compatibility

Avoid:

- renaming settings
- changing data types
- changing semantics

If unavoidable:

- provide migration logic
- preserve compatibility where possible

---

# 21. Documentation

Every user-facing setting should eventually be documented.

Include:

- purpose
- accepted values
- default value
- examples when useful

---

# 22. Pull request checklist

Before submitting a PR, verify:

- [ ] Setting follows existing conventions.
- [ ] Correct category used.
- [ ] Appropriate type selected.
- [ ] Validation defined.
- [ ] Sensible default provided.
- [ ] Default defined only once.
- [ ] Name is concise.
- [ ] Description is clear.
- [ ] Localization strings added.
- [ ] `_GLOBAL_LANG_FILES_` used where appropriate.
- [ ] Plugin-first approach followed where applicable.
- [ ] Frontend renders automatically.
- [ ] Backend uses existing configuration helpers.
- [ ] No unnecessary frontend code added.
- [ ] No duplicated parsing logic.
- [ ] Backwards compatibility maintained.
- [ ] Documentation updated if required.

---

# References

- https://docs.netalertx.com/PLUGINS_DEV_SETTINGS/
- https://docs.netalertx.com/SETTINGS_SYSTEM/
- https://docs.netalertx.com/PLUGINS_OVERVIEW/
