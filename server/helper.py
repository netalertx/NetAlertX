"""Colection of generic functions to support NetAlertX"""

import ast
import io
import sys
import datetime
import os
import re
import unicodedata
import subprocess
import json
import requests
import base64
import hashlib
import random
import string
import ipaddress
from pathlib import Path

import conf
from const import applicationPath, fullConfPath, fullConfFolder, fullDbPath, dbPath, confPath, apiPath
from logger import mylog
from models.user_events_queue_instance import UserEventsQueueInstance
from utils.atomic_write import write_file_atomically

# Register NetAlertX directories using runtime configuration
INSTALL_PATH = applicationPath


# -------------------------------------------------------------------------------
# File system permission handling
# -------------------------------------------------------------------------------
# check RW access of DB and config file
def checkPermissionsOK():
    # global confR_access, confW_access, dbR_access, dbW_access

    confR_access = os.access(fullConfPath, os.R_OK)
    confW_access = os.access(fullConfPath, os.W_OK)
    dbR_access = os.access(fullDbPath, os.R_OK)
    dbW_access = os.access(fullDbPath, os.W_OK)

    mylog("none", ["\n"])
    mylog("none", "The backend restarted (started). If this is unexpected check https://bit.ly/NetAlertX_debug for troubleshooting tips.")
    mylog("none", ["\n"])
    mylog("none", ["Permissions check (All should be True)"])
    mylog("none", ["------------------------------------------------"])
    mylog("none", ["  ", confPath, " | ", " READ  | ", confR_access])
    mylog("none", ["  ", confPath, " | ", " WRITE | ", confW_access])
    mylog("none", ["  ", dbPath, "       | ", " READ  | ", dbR_access])
    mylog("none", ["  ", dbPath, "       | ", " WRITE | ", dbW_access])
    mylog("none", ["------------------------------------------------"])

    # return dbR_access and dbW_access and confR_access and confW_access
    return (confR_access, dbR_access)


# -------------------------------------------------------------------------------
def initialiseFile(pathToCheck, defaultFile):
    # if file not readable (missing?) try to copy over the backed-up (default) one
    if str(os.access(pathToCheck, os.R_OK)) == "False":
        mylog("none", ["[Setup] (" + pathToCheck + ") file is not readable or missing. Trying to copy over the default one."],)
        try:
            # try runnning a subprocess
            p = subprocess.Popen(
                ["cp", defaultFile, pathToCheck],
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
            )
            stdout, stderr = p.communicate()

            if str(os.access(pathToCheck, os.R_OK)) == "False":
                mylog("none", "[Setup] ⚠ ERROR copying (" + defaultFile + ") to (" + pathToCheck + "). Ensure Read & Write access to the parent directory.")
            else:
                mylog("none", ["[Setup] (" + defaultFile + ") copied over successfully to (" + pathToCheck + ")."],)

            # write stdout and stderr into .log files for debugging if needed
            # logResult(stdout, stderr)  # TO-DO should be changed to mylog

        except subprocess.CalledProcessError as e:
            # An error occured, handle it
            mylog("none", ["[Setup] ⚠ ERROR copying (" + defaultFile + "). Make sure the app has Read & Write access to " + pathToCheck],)
            mylog("none", [e.output])


# -------------------------------------------------------------------------------
def filePermissions():
    # check and initialize .conf
    (confR_access, dbR_access) = checkPermissionsOK()  # Initial check

    if confR_access is False:
        initialiseFile(fullConfPath, f"{INSTALL_PATH}/back/app.conf")

    # check and initialize .db
    if dbR_access is False:
        initialiseFile(fullDbPath, f"{INSTALL_PATH}/back/app.db")


# -------------------------------------------------------------------------------
# File manipulation methods
# -------------------------------------------------------------------------------
# -------------------------------------------------------------------------------
def get_file_content(path):
    f = open(path, "r")
    content = f.read()
    f.close()

    return content


# -------------------------------------------------------------------------------
def write_file(pPath, pText):
    # Convert pText to a string if it's a dictionary
    if isinstance(pText, dict):
        pText = json.dumps(pText)

    # Convert pText to a string if it's a list
    if isinstance(pText, list):
        for item in pText:
            write_file(pPath, item)

    else:
        # Write the text using the correct Python version
        if sys.version_info < (3, 0):
            file = io.open(pPath, mode="w", encoding="utf-8")
            file.write(pText.decode("unicode_escape"))
            file.close()
        else:
            file = open(pPath, "w", encoding="utf-8")
            if pText is None:
                pText = ""
            file.write(pText)
            file.close()


# -------------------------------------------------------------------------------
# Setting methods
# -------------------------------------------------------------------------------

SETTINGS_CACHE = {}
SETTINGS_LASTCACHEDATE = 0
SETTINGS_SECONDARYCACHE = {}


# -------------------------------------------------------------------------------
#  Return whole setting touple
def get_setting(key):
    """
    Retrieve the full setting tuple (dictionary) for a given key from the JSON settings file.

    - Uses a cache to avoid re-reading the file if it hasn't changed.
    - Loads settings from `table_settings.json` located at `apiPath`.
    - Returns `None` if the key is not found or the file cannot be read.

    Args:
        key (str): The key of the setting to retrieve.

    Returns:
        dict | None: The setting dictionary for the key, or None if not found.
    """
    global SETTINGS_LASTCACHEDATE, SETTINGS_CACHE, SETTINGS_SECONDARYCACHE

    settingsFile = apiPath + "table_settings.json"
    try:
        fileModifiedTime = os.path.getmtime(settingsFile)
    except FileNotFoundError:
        mylog("none", [f"[Settings] ⚠ Settings file not found: {settingsFile} (backend may still be initializing)"])
        return None

    mylog("trace", f"[Import table_settings.json] checking table_settings.json file SETTINGS_LASTCACHEDATE: {SETTINGS_LASTCACHEDATE} fileModifiedTime: {fileModifiedTime}")

    # Use cache if file hasn't changed
    if fileModifiedTime == SETTINGS_LASTCACHEDATE and SETTINGS_CACHE:
        mylog("trace", ["[Import table_settings.json] using cached version"])
        return SETTINGS_CACHE.get(key)

    # invalidate CACHE
    SETTINGS_CACHE = {}
    SETTINGS_SECONDARYCACHE = {}

    # Load JSON and populate cache
    try:
        with open(settingsFile, "r") as json_file:
            data = json.load(json_file)
            SETTINGS_CACHE = {item["setKey"]: item for item in data.get("data", [])}
    except json.JSONDecodeError:
        mylog("none", [f"[Settings] ⚠ JSON decode error in file {settingsFile}"])
        return None
    except ValueError as e:
        mylog("none", [f"[Settings] ⚠ Value error: {e} in file {settingsFile}"])
        return None

    # Only update file date when we successfully parsed the file
    SETTINGS_LASTCACHEDATE = fileModifiedTime

    if key not in SETTINGS_CACHE:
        mylog("verbose", [f"[Settings] INFO - setting_missing - {key} not in {settingsFile}"],)
        return None

    return SETTINGS_CACHE[key]


# -------------------------------------------------------------------------------
def read_config_file(filename):
    """Parse app.conf (valid Python source, one assignment per setting) and
    return its key:value pairs as a dict, with values already in their real
    Python type - no caching of its own, so every call re-reads and re-execs
    the file fresh. Moved here from initialise.py so api_server_start.py can
    import it too (importing it from initialise.py directly would be
    circular: initialise.py -> api.py -> api_server_start.py).
    """
    mylog("minimal", "[Config] reading config file")
    code = compile(filename.read_text(), filename.name, "exec")
    confDict = {}  # config dictionary
    exec(code, {"__builtins__": {}}, confDict)
    return confDict


class AppConfRestoreError(Exception):
    """Raised by restore_app_conf() when the uploaded content fails
    validation - the caller (the REST route) decides how to surface this;
    nothing is ever written to app.conf when this is raised."""


_APP_CONF_LINE_RE = re.compile(r'^([A-Za-z0-9_]+)=(.*)$')

#: Expected Python type(s) for each registered dataType, checked against
#: what ast.literal_eval() actually parses a value to - see
#: _parse_literal_value()'s own docstring for why literal_eval (not a
#: hand-rolled shape regex) is the validator here.
_APP_CONF_EXPECTED_TYPE = {
    "string": str,
    "integer": (int, float),
    "boolean": bool,
    "array": list,
}


def _parse_literal_value(raw_value, data_type):
    """Parse raw_value as a Python literal via ast.literal_eval() and check
    the result's type matches what `data_type` expects. Returns a
    `(parsed_value, ok)` tuple - `ok` is False (and `parsed_value` is
    meaningless) on any failure: not a valid Python literal at all, or the
    wrong type for this key's registered dataType. A tuple, not a bare
    `None`-on-failure return, since `None` can't double as "invalid" here -
    none of this codebase's registered dataTypes ever legitimately parse to
    Python's own `None`, but relying on that accidentally would be fragile.

    ast.literal_eval() - not a hand-rolled shape-check regex - is the
    validator for two reasons found by an external review of the first
    (regex-based) implementation: (1) it parses the *real* Python grammar,
    so it naturally accepts whitespace variation inside list literals and a
    trailing `# comment` on a value line (both present in real shipped
    app.conf templates, e.g. LOADED_PLUGINS's own space-separated array and
    SMTP_RUN's own inline comment) without a bespoke exception for each
    shape; and (2) it naturally *rejects* a value that matches some
    approximate shape but isn't actually valid Python source (a leading-zero
    integer literal, a string with a truncated `\\x` escape) - the exact
    gap a regex approximation left open, which would otherwise only surface
    as a SyntaxError when app.conf is next exec()'d. It only ever parses a
    literal structure (strings, numbers, lists, booleans, None) - never a
    call, attribute access, or name lookup - so it's exactly as safe against
    the same injection shapes the regex version was built to reject, with a
    real parser behind the claim instead of an approximation of one.
    """
    try:
        parsed = ast.literal_eval(raw_value)
    except (ValueError, SyntaxError, TypeError, MemoryError, RecursionError):
        return None, False

    expected = _APP_CONF_EXPECTED_TYPE.get(data_type)
    if expected is None:
        return None, False
    # bool is a subclass of int in Python - isinstance(True, int) is True -
    # so an integer-typed key must explicitly reject a bare True/False, and
    # a boolean-typed key's own isinstance(parsed, bool) check already only
    # matches real bools, never needing the same exclusion in reverse.
    if data_type == "integer" and isinstance(parsed, bool):
        return None, False
    if not isinstance(parsed, expected):
        return None, False
    if data_type == "array" and not all(isinstance(e, str) for e in parsed):
        return None, False

    return parsed, True


def _settings_schema_from_conf():
    """Build a {setKey: dataType} map covering every currently-registered
    setting - from two sources, merged.

    conf.mySettings (the already-in-process, already-resolved registry
    get_setting_value() itself trusts, populated by ccd()/importConfigs()
    with no file read needed) covers every core setting and every
    *currently-loaded* plugin's settings - but `importConfigs()`
    (server/initialise.py) only calls ccd() for a plugin that's either
    named in LOADED_PLUGINS or whose own RUN setting isn't "disabled", so a
    currently-disabled plugin's settings are entirely absent from it. A
    real, legitimate app.conf backup still contains those settings though
    (e.g. `WEBHOOK_RUN='disabled'` while `WEBHOOK` isn't in LOADED_PLUGINS
    - confirmed in the real shipped
    install/production-filesystem/data/config/app.conf) - restore must
    accept them, or a real backup containing any disabled plugin's own
    settings (true of nearly every real installation) fails outright.

    _registered_defaults_by_key() fills that gap: it reads every plugin's
    config.json directly, independent of which plugins are currently
    loaded. Its entries are applied first and conf.mySettings's own
    entries applied second (so conf.mySettings wins for whatever it does
    cover, since that's the live/authoritative value for an active
    setting) - the union of both is the real, complete set of keys a
    restore should accept.
    """
    schema = {}

    for key, (raw_set_type, _default) in _registered_defaults_by_key().items():
        try:
            type_obj = parse_set_type_descriptor(raw_set_type)
        except (json.JSONDecodeError, TypeError):
            continue
        if isinstance(type_obj, dict) and "dataType" in type_obj:
            schema[key] = type_obj["dataType"]

    for entry in conf.mySettings:
        key = entry[0]
        raw_set_type = entry[3]
        try:
            type_obj = parse_set_type_descriptor(raw_set_type)
        except (json.JSONDecodeError, TypeError):
            continue
        if isinstance(type_obj, dict) and "dataType" in type_obj:
            schema[key] = type_obj["dataType"]
    return schema


def export_app_conf():
    """Return app.conf's current raw bytes, for the config-backup download
    feature - replaces query_config.php's generic file-serving role for
    this one file (05b's "replace data contracts, not PHP files" principle)."""
    return Path(fullConfPath).read_bytes()


def restore_app_conf(uploaded_text):
    """Validate and, on success, atomically write `uploaded_text` as the new
    app.conf - replacing query_replace_config.php's own unvalidated write
    for this file. Every non-comment, non-blank line must name a key that's
    currently registered (conf.mySettings), with no key repeated, and a
    value matching that key's exact registered dataType's shape - the
    literal inverse of saveSettings()'s own write branches
    (front/php/server/util.php). Rejects the whole restore, writing
    nothing, on the first problem found. A json-typed line (the only real
    case is __metadata, which nothing ever reads back - see
    loadSettingsSchema()'s own docstring on the PHP side) is always
    rejected outright, never silently dropped: a legitimate export
    (export_app_conf()) never emits one, so accepting and discarding it
    would be indistinguishable from writing it unexamined. On success,
    writes atomically and queues a backend restart, since a full app.conf
    replacement can change anything a single settings save can (e.g.
    LOADED_PLUGINS, CORS_ORIGINS).
    """
    # A bare "\r" (old Mac-style line ending, with no paired "\n") would
    # otherwise let a line merge into whatever precedes it when only
    # splitting on "\n" - e.g. "# backup\rREAL_KEY=True" reads as one
    # "comment" chunk here (skipped before reaching the per-line check
    # below) while Python's own universal-newline handling treats "\r" as a
    # real line break, executing REAL_KEY=True as its own statement once
    # this content is actually exec()'d. Rejected outright rather than
    # silently normalized, so the bytes written always match what was
    # validated, unchanged.
    if "\r" in uploaded_text:
        raise AppConfRestoreError("the uploaded file must use plain \\n line endings")

    schema = _settings_schema_from_conf()
    seen_keys = set()

    for line_number, line in enumerate(uploaded_text.split("\n"), start=1):
        stripped = line.strip()
        if stripped == "" or stripped.startswith("#"):
            continue

        match = _APP_CONF_LINE_RE.match(line)
        if not match:
            raise AppConfRestoreError(f"line {line_number} is not a valid setting line")

        key, raw_value = match.group(1), match.group(2)

        if key in seen_keys:
            raise AppConfRestoreError(f"{key} appears more than once")
        seen_keys.add(key)

        if key not in schema:
            raise AppConfRestoreError(f"{key} is not a registered setting")

        data_type = schema[key]

        if data_type == "none":
            parsed, ok = _parse_literal_value(raw_value, "string")
            ok = ok and parsed == ""
        elif data_type in _APP_CONF_EXPECTED_TYPE:
            parsed, ok = _parse_literal_value(raw_value, data_type)
        else:
            # json (always __metadata in practice) or any other registered
            # type - never accepted in a restore, see this function's own
            # docstring.
            ok = False

        if not ok:
            raise AppConfRestoreError(f"{key}'s value is not valid for its registered type ({data_type})")

    write_file_atomically(fullConfPath, uploaded_text, mode=0o600)

    queued, queue_message = UserEventsQueueInstance().add_event("cron_restart_backend")
    if not queued:
        # The file is already restored at this point (the write above
        # succeeded) - this only means the automatic restart didn't get
        # scheduled, not that the restore itself failed. Surfaced as its
        # own distinct outcome so a caller doesn't read "success" and
        # assume the backend will pick up the change on its own.
        raise AppConfRestoreError(
            f"app.conf was restored, but scheduling the backend restart failed: {queue_message}"
        )


#: Permissive default kept deliberately for a documented migration window, so
#: nothing relying on today's undocumented behaviour breaks on upgrade. Note
#: that once this release writes it into an instance's own app.conf, that saved
#: value wins over any later change to this literal - tightening it for an
#: already-upgraded instance needs a real migration, not just a new default.
#: Moved here from initialise.py (same reason as cors_origins_from_env() below)
#: so _registered_defaults_by_key() can resolve CORS_ORIGINS's registered
#: default too, not just plugin-registered settings - without this, importing
#: initialise.py (which pulls in the DB layer, the scheduler, the plugin
#: manager, ...) just to read one literal would be a heavy, risky dependency
#: for a module as widely and lightly imported as this one.
CORS_ORIGINS_DEFAULT = ["*"]

#: Settings-UI widget for CORS_ORIGINS: an editable list of origin strings.
CORS_ORIGINS_WIDGET = '{"dataType":"array","elements":[{"elementType":"input","elementOptions":[{"placeholder":"https://example.com"},{"suffix":"_in"},{"cssClasses":"col-sm-10"},{"prefillValue":"null"}],"transformers":[]},{"elementType":"button","elementOptions":[{"sourceSuffixes":["_in"]},{"separator":""},{"cssClasses":"col-xs-12"},{"onClick":"addList(this,false)"},{"getStringKey":"Gen_Add"}],"transformers":[]},{"elementType":"select","elementHasInputValue":1,"elementOptions":[{"multiple":"true"},{"readonly":"true"},{"editable":"true"}],"transformers":[]},{"elementType":"button","elementOptions":[{"sourceSuffixes":[]},{"separator":""},{"cssClasses":"col-xs-6"},{"onClick":"removeAllOptions(this)"},{"getStringKey":"Gen_Remove_All"}],"transformers":[]},{"elementType":"button","elementOptions":[{"sourceSuffixes":[]},{"separator":""},{"cssClasses":"col-xs-6"},{"onClick":"removeFromList(this)"},{"getStringKey":"Gen_Remove_Last"}],"transformers":[]}]}'   # noqa: E501 - inline JSON


# -------------------------------------------------------------------------------
def cors_origins_from_env():
    """Return the origins an operator set via the CORS_ORIGINS environment
    variable, or None if it's unset/empty.

    Moved here from initialise.py (where register_cors_origins_setting()
    still calls it) so cors_utils.py can check the same precedence without
    a circular import: initialise.py -> api.py -> api_server_start.py ->
    cors_utils.py already forms a cycle, so cors_utils.py cannot import
    initialise.py directly. This env var is a dedicated override
    (distinct from the general-purpose APP_CONF_OVERRIDE/
    app_conf_override.json mechanism _read_app_conf_override() handles)
    that register_cors_origins_setting() gives outright precedence over
    app.conf via ccd()'s forceDefault=True - like that override, it's
    never written back into app.conf, so a direct app.conf read alone
    would silently ignore it.
    """
    raw = os.environ.get("CORS_ORIGINS", "")
    origins = [entry.strip().rstrip("/") for entry in raw.split(",") if entry.strip()]
    return origins or None


# -------------------------------------------------------------------------------
def _read_app_conf_override():
    """Return app_conf_override.json's parsed contents, or {} if it's
    absent/unreadable/malformed.

    entrypoint.d/35-apply-conf-override.sh writes this file from the
    APP_CONF_OVERRIDE env var; importConfigs() (server/initialise.py)
    applies its entries via ccd() with forceDefault=True on every import
    cycle, which always wins over whatever app.conf itself contains for
    that key - confirmed by reading that handling directly. Unlike
    app.conf, this file is static for the container's lifetime (derived
    once from an env var at startup), so there's no freshness concern in
    reading it - only a correctness one if it's skipped entirely.
    """
    override_path = os.path.join(fullConfFolder, "app_conf_override.json")
    try:
        with open(override_path, "r") as f:
            overrides = json.load(f)
    except FileNotFoundError:
        return {}
    except (OSError, json.JSONDecodeError) as e:
        mylog("none", [f"[Config] Could not read {override_path} ({e}) - ignoring overrides for this read."])
        return {}
    return overrides if isinstance(overrides, dict) else {}


# -------------------------------------------------------------------------------
def _registered_defaults_by_key():
    """Build a {composite_key: (set_type, default_value)} map covering every
    plugin-registered setting, straight from each plugin's config.json on
    disk, plus the one non-plugin ("core") setting known to reach this path:
    CORS_ORIGINS (registered directly via ccd() in server/initialise.py's
    register_cors_origins_setting(), not through any plugin's config.json -
    if a future core setting is added to the documented caller list in
    get_setting_values_fresh()'s own docstring, add it here too).

    Bypasses both conf.mySettings and get_setting()/table_settings.json:
    neither is safe for resolving a key absent from app.conf.
    get_setting_value() checks conf.mySettings before its own fallback, and
    get_setting()'s table_settings.json export is written by the exact same
    ccd() call that rebuilds conf.mySettings (server/initialise.py) - so
    get_setting()["setValue"] is the last *imported* value (the user's
    app.conf value when it was present), not the registered default, and
    carries the identical one-main-loop-cycle staleness. If a key was
    present in app.conf moments ago and just got removed, both sources can
    still read back that stale pre-removal value until the next
    importConfigs() cycle re-exports them. Reading config.json directly
    (via get_plugins_configs(), which re-reads every plugin folder from
    disk on each call - plugin definitions are static, so there's nothing
    for it to cache or lag behind) is the only source with no import-cycle
    dependency at all.

    Called at most once per get_setting_values_fresh()/get_setting_value_fresh()
    call (see their own callers), not once per absent key in the batch -
    get_plugins_configs() opens and parses every plugin's config.json on
    every call, so doing that once per key in e.g. a 14-key LDAP settings
    batch would mean 14 full plugin-directory scans for one answer.

    Local import: utils.plugin_utils already imports from this module, so
    a top-level import here would be circular (same pattern already used
    by server/database.py and server/db/db_helper.py to resolve a
    different helper.py circular-import case).
    """
    from utils.plugin_utils import get_plugins_configs

    registry = {"CORS_ORIGINS": (CORS_ORIGINS_WIDGET, CORS_ORIGINS_DEFAULT)}
    for plugin in get_plugins_configs(True):
        prefix = plugin["unique_prefix"]
        for setting in plugin["settings"]:
            registry[f"{prefix}_{setting['function']}"] = (setting["type"], setting["default_value"])
    return registry


# -------------------------------------------------------------------------------
def _registered_default_value(key, default, registry):
    """Resolve *key*'s registered default from *registry* (see
    _registered_defaults_by_key()), or *default* if *key* isn't a
    registered setting at all.
    """
    entry = registry.get(key)
    if entry is None:
        return default
    set_type, default_value = entry
    return setting_value_to_python_type(set_type, default_value)


# -------------------------------------------------------------------------------
def _fresh_value_from_snapshot(key, overrides, config_values, read_failed, default, use_cache, get_registry, fallback_to_cache=True):
    """Resolve one *key* against an already-taken (overrides, config_values)
    snapshot - the shared per-call-site logic behind both
    get_setting_value_fresh() and get_setting_values_fresh(), factored out
    so a multi-key caller resolves every key against the *same* snapshot
    instead of each key re-reading app.conf/app_conf_override.json
    independently (see get_setting_values_fresh()'s own docstring for why
    that distinction is load-bearing, not just a DRY nicety).

    *get_registry* is a zero-arg callable returning the
    _registered_defaults_by_key() map, lazily memoized by the caller so
    it's built at most once per get_setting_values_fresh() call (and not
    at all if no key in the batch ends up needing it) rather than once per
    key - see _registered_defaults_by_key()'s own docstring for why that
    matters.

    Override precedence matches importConfigs()'s own ccd() behavior
    (forceDefault=True - an APP_CONF_OVERRIDE entry always wins over
    app.conf). An override's raw JSON value is converted through
    setting_value_to_python_type() using the setting's own registered
    setType (the same conversion get_setting_value() already applies to
    every other source) - a plain `return overrides[key]` would hand back
    e.g. the literal string "false" for a boolean setting, and
    bool("false") is True in Python, silently inverting it. Falls back to
    the raw value only if the key isn't a registered setting at all (no
    type to convert against). skip_textarea_decode=True, matching how an
    env-overridden value is already treated elsewhere: an override value
    was never run through settings_utils.js's save-time JSON escaping, so
    decoding it as if it had been would corrupt it.

    Otherwise uses *config_values* (app.conf's own direct-read snapshot,
    already correctly typed since app.conf is valid Python source) if
    *key* is present there and the read didn't fail.

    A key genuinely absent from a *successfully* read app.conf (e.g.
    LDAP_enabled/SETPWD_enable_password on a fresh install - back/app.conf's
    own template ships with neither line present at all, and the same is
    true the instant an operator removes an existing line) is not a
    staleness risk the way a failed read is: the file was read completely,
    so "this key isn't set" is the real, current answer, not a stale guess.
    That case always resolves to the key's own registered default via
    _registered_default_value(), regardless of *fallback_to_cache* - never
    get_setting_value(), which would be safe for a never-set key (fresh
    install) but not for one just removed: conf.mySettings can still carry
    that key's stale pre-removal value until the main loop's next rebuild,
    independent of use_cache (see _registered_default_value()'s own
    docstring). Resolving the registered default directly, bypassing
    conf.mySettings altogether, is correct for both sub-cases and avoids
    the staleness window either way. Returning None here instead would
    fail every security-critical caller closed on any installation that
    has never saved these settings even once.

    *read_failed* being False does not by itself mean *config_values* is
    trustworthy as "a complete config with this key legitimately absent" -
    get_setting_values_fresh() also sets it True for a *successful* parse
    that yielded zero settings at all (an empty app.conf), since that's
    never a real deployment's complete state (even the fresh-install
    template has dozens of lines) and is the exact shape saveSettings()'s
    single-file-bind-mount fallback can momentarily produce by truncating
    app.conf before writing its replacement (front/php/server/util.php).
    Without that, a reader catching that window would see every key as
    "absent" and resolve SETPWD_enable_password/LDAP_enabled to their
    False defaults - which, for the password-protected-login-gate caller
    specifically, means issuing a credential-free admin session during a
    sub-millisecond race on a config change unrelated to either setting,
    one that can keep validating afterwards once the real (protected)
    policy is restored and its own fingerprint is computed fresh at
    issuance. Routing this through *read_failed* instead reuses the
    already-correct, already-tested fail-safe behavor below.

    *fallback_to_cache* only gates that *read_failed* case (the file
    couldn't be read/parsed at all, or parsed to nothing) - there, falling
    back to a cached value really could be stale relative to whatever
    change is in flight, so a caller comparing against the genuinely
    current policy passes fallback_to_cache=False to get None instead of
    a guess (see get_setting_values_fresh()'s own docstring).
    """
    if key in overrides:
        raw = overrides[key]
        setting = get_setting(key)
        if setting is None:
            return raw
        raw_text = raw if isinstance(raw, str) else str(raw)
        return setting_value_to_python_type(setting["setType"], raw_text, skip_textarea_decode=True)
    if not read_failed and key in config_values:
        return config_values[key]
    if not read_failed:
        return _registered_default_value(key, default, get_registry())
    if not fallback_to_cache:
        return None
    return get_setting_value(key, default, use_cache=use_cache)


# -------------------------------------------------------------------------------
def get_setting_values_fresh(keys, defaults=None, use_cache=True, fallback_to_cache=True):
    """Like get_setting_value_fresh(), but resolves every key in *keys*
    against one consistent snapshot (one app_conf_override.json read, one
    app.conf read) instead of a separate snapshot per key.

    Needed whenever multiple settings are combined into a single policy
    decision (e.g. "is password protection enabled" = SETPWD_enable_password
    OR LDAP_enabled): resolving them independently is a TOCTOU gap - a
    settings save landing between the two reads can make the first read
    see the old value and the second see the new one, producing a combined
    answer neither the old nor the new configuration would actually give
    (e.g. both reads land on a momentarily-false key even though every real
    on-disk configuration, before and after the save, requires a
    credential). Reading both from one snapshot closes that window:
    whichever version of app.conf this call observes, every key in *keys*
    is resolved against that same version.

    *defaults* is an optional {key: default} mapping (keys not present
    default to "", matching get_setting_value_fresh()'s own default).

    *fallback_to_cache*, when False, returns None for a key whose direct
    app.conf read genuinely *failed* - the file itself couldn't be
    read/parsed, or it parsed to zero settings at all (see
    _fresh_value_from_snapshot()'s own docstring for why an empty parse is
    treated the same as a read failure here, not as "every key legitimately
    absent") - instead of falling through to get_setting_value()'s own
    conf.mySettings-backed cache. Needed by a caller comparing "the policy
    right now" against a value recorded earlier (e.g. a session's
    issuance-time policy fingerprint): the cache fallback is the right
    behavior for an ordinary read (some current answer beats none), but
    wrong there - the fallback can return a stale cached value, and the
    direct read is most likely to fail during the exact narrow window
    app.conf is being rewritten by the same settings save whose effect the
    comparison is trying to detect, when that stale value is most likely
    to be the *old*, pre-save state. A None lets such a caller fail closed
    on uncertainty instead of silently treating "can't currently tell" as
    "unchanged". This does *not* apply to a key that's simply absent from
    an otherwise successfully, non-emptily read app.conf (never written,
    not stale) - that always resolves to its own registered default
    (_registered_default_value()) regardless of *fallback_to_cache*, or
    every security-critical caller would fail closed permanently on any
    installation that's never saved that setting even once.

    Returns a dict of key -> value, one entry per *keys*.
    """
    if defaults is None:
        defaults = {}
    overrides = _read_app_conf_override()
    try:
        config_values = read_config_file(Path(fullConfPath))
        # A successful parse that yielded zero settings is never a real
        # deployment's complete config (see _fresh_value_from_snapshot()'s
        # docstring) - treat it as a failed read, not "every key absent".
        read_failed = not config_values
    except (OSError, SyntaxError, ValueError) as e:
        mylog("none", [f"[Config] Could not read app.conf directly for {list(keys)} ({e}) - falling back to the cached setting value."])
        config_values = {}
        read_failed = True

    registry_box = []

    def get_registry():
        """Lazily build and memoize the registered-defaults registry for this one batch call."""
        if not registry_box:
            registry_box.append(_registered_defaults_by_key())
        return registry_box[0]

    return {
        key: _fresh_value_from_snapshot(key, overrides, config_values, read_failed, defaults.get(key, ""), use_cache, get_registry, fallback_to_cache)
        for key in keys
    }


# -------------------------------------------------------------------------------
def get_setting_value_fresh(key, default="", use_cache=True):
    """Like get_setting_value(), but for a setting whose change must take
    effect the instant app.conf is written, not whenever the main loop's
    own periodic importConfigs() cycle next happens to run.

    use_cache=False alone does NOT achieve that - see get_setting_value()'s
    own docstring: it only skips SETTINGS_SECONDARYCACHE, not the
    conf.mySettings snapshot underneath it, which is the actual thing that
    stays stale. Confirmed live that this snapshot can lag a just-saved
    app.conf change by minutes under load, not the handful of seconds a
    caller might assume - a real, security-relevant case: an operator
    enabling password protection (or changing the password, or toggling
    LDAP) expects it to apply to the very next request, not eventually.

    A thin single-key convenience over get_setting_values_fresh() - see
    that function's own docstring for the override-precedence and
    app.conf-direct-read mechanics. A caller that needs more than one
    setting evaluated as a single policy decision (not just read
    independently) should call get_setting_values_fresh() directly instead
    of multiple calls to this function - see its docstring for why.
    """
    return get_setting_values_fresh([key], defaults={key: default}, use_cache=use_cache)[key]


# -------------------------------------------------------------------------------
#  Return setting value
def get_setting_value(key, default="", use_cache=True):
    """
    Retrieve a setting value from configuration.

    - First checks if `conf.mySettings` is populated and contains the key.
    - Falls back to `get_setting(key)` if not found.
    - Converts the raw stored value into the correct Python type
      using `setting_value_to_python_type`. A textarea value that is
      environment-variable-overridden is passed through unescaped - it
      never went through settings_utils.js's save-time JSON escaping,
      so decode_textarea_escapes() must not run on it (see
      setting_value_to_python_type's skip_textarea_decode parameter).

    Args:
        key (str): The setting key to look up.
        default (Any): Value to return when the key is not found. Defaults
            to "" for backwards compatibility with call sites that already
            treat an empty string as "missing".
        use_cache (bool): If False, skip the SETTINGS_SECONDARYCACHE read
            and always re-resolve from conf.mySettings/get_setting(). The
            cache is still populated either way, for the benefit of other
            callers. SETTINGS_SECONDARYCACHE has no invalidation tied to
            conf.mySettings being replaced (only get_setting()'s own
            table_settings.json-mtime check clears it, and only as a side
            effect of a different key) - importConfigs() rebuilds
            conf.mySettings on every main-loop iteration specifically so
            settings changes apply without a restart, so a caller that
            needs to see that reload (e.g. a setting a user can toggle at
            runtime) must pass use_cache=False rather than get a value
            frozen at its first-ever resolution for the rest of the
            process's uptime.

    Returns:
        Any: The Python-typed setting value, or `default` if not found.
    """

    # Returns default if not found
    value = default

    # lookup key in secondary cache
    if use_cache and key in SETTINGS_SECONDARYCACHE:
        return SETTINGS_SECONDARYCACHE[key]
    # Prefer conf.mySettings if available
    if hasattr(conf, "mySettings") and conf.mySettings:
        # conf.mySettings is a list of tuples, find by key (tuple[0])
        for item in conf.mySettings:
            if item[0] == key:
                set_type = item[3]  # type
                set_value = item[5]  # value
                overridden_by_env = bool(item[8]) if len(item) > 8 else False
                if isinstance(set_value, (list, dict)):
                    value = setting_value_to_python_type(set_type, set_value, overridden_by_env)
                else:
                    value = setting_value_to_python_type(set_type, str(set_value), overridden_by_env)

                SETTINGS_SECONDARYCACHE[key] = value

                return value

    # Otherwise fall back to retrieve from json
    setting = get_setting(key)

    if setting is not None:
        # mylog('none', [f'[SETTINGS] setting json:{json.dumps(setting)}'])

        set_type = "Error: Not handled"
        set_value = "Error: Not handled"

        set_value = setting[
            "setValue"
        ]  # Setting value (Value (upper case) = user overridden default_value)
        set_type = setting[
            "setType"
        ]  # Setting type  # lower case "type" - default json value vs uppper-case "setType" (= from user defined settings)
        overridden_by_env = bool(setting.get("setOverriddenByEnv", False))

        value = setting_value_to_python_type(set_type, set_value, overridden_by_env)
        SETTINGS_SECONDARYCACHE[key] = value

    return value


# -------------------------------------------------------------------------------
def decode_textarea_escapes(value):
    """Decode the JSON-string-body escaping front/js/settings_utils.js applies
    to a textarea setting on save (`JSON.stringify(value).slice(1, -1)`), e.g.
    turning a stored literal "\\n" back into a real newline. Needed because
    app.conf stores one setting per line, so a multi-line textarea value must
    be escaped onto a single line before it's written - this is the matching
    decode for any consumer that wants the real, multi-line value back.
    An environment-variable-overridden value is never JSON-escaped and must
    not reach this function at all - see setting_value_to_python_type()'s
    skip_textarea_decode parameter, which is the caller's responsibility to
    set correctly; this function has no way to tell on its own. What's left
    falls back to the raw value if it isn't valid escaped-JSON content
    (e.g. legacy data saved before this existed, or a hand-edited app.conf
    value with an incidental backslash - a known, accepted gap, since
    nothing distinguishes that case from a genuine UI-saved one at this
    point), or if it decodes to a lone UTF-16 surrogate (e.g. a "\\ud800"
    escape with no matching low surrogate) - valid JSON syntax, but not a
    valid Unicode scalar value, so a later strict UTF-8 write (e.g. the
    notification report writer) would crash on it. Decoding is only ever a
    display/consumption nicety here; it's never worth crashing the caller
    over.
    """
    if not isinstance(value, str) or value == "":
        return value
    try:
        decoded = json.loads(f'"{value}"')
    except (json.JSONDecodeError, ValueError):
        return value
    try:
        decoded.encode("utf-8")
    except UnicodeEncodeError:
        return value
    return decoded


# -------------------------------------------------------------------------------
def parse_set_type_descriptor(set_type):
    """Parse a setType descriptor in either of its two real quoting styles:
    already-valid JSON (double-quoted - decoded directly, so a literal
    apostrophe inside its own string content, e.g. "don't", is never
    touched), or Python-dict-repr style (single-quoted, used by some
    plugins' config.json). A blind global single-to-double-quote swap
    corrupts the second style the moment any single-quoted value itself
    contains a literal double quote (confirmed on a real setting:
    CUSTPROP_actions's placeholder embeds raw HTML like
    '<i class="far fa-trash-alt"></i>', and a global swap turns that into
    three competing, prematurely-closing quotes). Only single quotes that
    are themselves acting as a Python string delimiter are swapped (matched
    pairwise, backslash-escape aware); any double quote found inside that
    matched content is escaped first so it can't prematurely close the JSON
    string it's about to become part of. Ported from
    front/php/server/util.php's parseSetTypeDescriptor(), which already
    fixes this same quoting ambiguity on the PHP side."""
    try:
        return json.loads(str(set_type))
    except json.JSONDecodeError:
        pass

    def _repl(match):
        """Convert one matched single-quoted Python string delimiter pair
        into a double-quoted JSON one: un-escape the Python-only `\\'`
        sequence back to a literal `'` (no longer needs escaping once the
        delimiter is no longer `'`), then escape any literal `"` so it
        can't prematurely close the JSON string it's about to become
        part of."""
        inner = match.group(1).replace("\\'", "'").replace('"', '\\"')
        return '"' + inner + '"'

    candidate = re.sub(r"'((?:\\.|[^'\\])*)'", _repl, str(set_type))
    return json.loads(candidate)


def setting_value_to_python_type(set_type, set_value, skip_textarea_decode=False):
    """skip_textarea_decode must be True when set_value is known to not have
    come through settings_utils.js's save-time JSON escaping (currently:
    an environment-variable-overridden setting, per get_setting_value()) -
    decode_textarea_escapes() would otherwise misread a literal backslash
    in that raw value (e.g. "C:\\new_folder") as an escape sequence. A
    hand-edited app.conf value has no such signal to key off and is a
    known, accepted gap - see decode_textarea_escapes()'s own docstring.
    """
    value = "----not processed----"

    # "type": {"dataType":"array", "elements": [{"elementType" : "select", "elementOptions" : [{"multiple":"true"}] ,"transformers": []}]}

    setTypJSN = parse_set_type_descriptor(set_type)

    # Handle different types of settings based on set_type dictionary
    dataType = setTypJSN.get("dataType", "")
    elements = setTypJSN.get("elements", [])

    # Ensure there's at least one element in the elements list
    if not elements:
        mylog("none", [f"[HELPER] No elements provided in set_type: {set_type} "])
        return value

    # Find the first element where elementHasInputValue is 1
    element_with_input_value = next(
        (elem for elem in elements if elem.get("elementHasInputValue") == 1), None
    )

    # If no such element is found, use the last element
    if element_with_input_value is None:
        element_with_input_value = elements[-1]

    elementType = element_with_input_value.get("elementType", "")
    elementOptions = element_with_input_value.get("elementOptions", [])
    transformers = element_with_input_value.get("transformers", [])

    # Convert value based on dataType and elementType
    if dataType == "string" and elementType in [
        "input",
        "select",
        "textarea",
        "datatable",
    ]:
        value = reverseTransformers(str(set_value), transformers)
        if elementType == "textarea" and not skip_textarea_decode:
            value = decode_textarea_escapes(value)

    elif dataType == "integer" and (elementType == "input" or elementType == "select"):
        # handle storing/retrieving boolean values as 1/0
        if isinstance(set_value, str) and set_value.lower() not in ["true", "false"]:
            value = int(set_value)

        elif isinstance(set_value, bool):
            value = 1 if set_value else 0

        elif isinstance(set_value, str):
            value = 1 if set_value.lower() == "true" else 0

        else:
            value = int(set_value)

    # boolean handling
    elif dataType == "boolean" and elementType == "input":
        if isinstance(set_value, str):
            value = set_value.lower() in ["true", "1"]
        elif isinstance(set_value, bool):
            value = set_value
        else:
            value = str(set_value).lower() in ["true", "1"]

    # array handling
    elif dataType == "array" and elementType == "select":
        if isinstance(set_value, str):
            try:
                value = json.loads(set_value.replace("'", "\""))

            except json.JSONDecodeError as e:
                mylog("none", [f"[setting_value_to_python_type] Error decoding JSON object: {e}"],)
                mylog("none", [set_value])
                value = []

        elif isinstance(set_value, list):
            value = set_value

        # Always apply transformers (base64, etc.) to array entries
        value = reverseTransformers(value, transformers)

    elif dataType == 'object' and elementType == 'input':
        if isinstance(set_value, str):
            try:
                value = reverseTransformers(json.loads(set_value), transformers)
            except json.JSONDecodeError as e:
                mylog("none", [f"[setting_value_to_python_type] Error decoding JSON object: {e}"],)
                mylog("none", [{set_value}])
                value = {}

        elif isinstance(set_value, dict):
            value = set_value

    elif (
        dataType == "string" and elementType == "input" and any(opt.get("readonly") == "true" for opt in elementOptions)
    ):
        value = reverseTransformers(str(set_value), transformers)

    elif (
        dataType == "string" and elementType == "input" and any(opt.get("type") == "password" for opt in elementOptions) and "sha256" in transformers
    ):
        value = hashlib.sha256(set_value.encode()).hexdigest()

    if value == "----not processed----":
        mylog("none", [f"[HELPER] ⚠ ERROR not processed set_type:  {set_type} "])
        mylog("none", [f"[HELPER] ⚠ ERROR not processed set_value: {set_value} "])

    return value


# -------------------------------------------------------------------------------
# Environment helper
def get_env_setting_value(key, default=None):
    """Return a typed value from environment variable if present.

    - Parses booleans (1/0, true/false, yes/no, on/off).
    - Tries to parse ints and JSON literals where sensible.
    - Returns `default` when env var is not set.
    """
    val = os.environ.get(key)
    if val is None:
        return default

    v = val.strip()
    # Booleans
    low = v.lower()
    if low in ("1", "true", "yes", "on"):
        return True
    if low in ("0", "false", "no", "off"):
        return False

    # Integer
    try:
        if re.fullmatch(r"-?\d+", v):
            return int(v)
    except Exception:
        pass

    # JSON-like (list/object/true/false/null/number)
    try:
        return json.loads(v)
    except Exception:
        # Fallback to raw string
        return v


# -------------------------------------------------------------------------------
def updateSubnets(scan_subnets):
    """
    Normalize scan subnet input into a list of subnets.

    Parameters:
        scan_subnets (str or list): A single subnet string or a list of subnet strings.

    Returns:
        list: A list containing all subnets. If a single subnet is provided, it is returned as a single-element list.
    """
    subnets = []

    # multiple interfaces
    if isinstance(scan_subnets, list):
        for interface in scan_subnets:
            subnets.append(interface)
    # one interface only
    else:
        subnets.append(scan_subnets)

    return subnets


# -------------------------------------------------------------------------------
# Reverse transformed values if needed
def reverseTransformers(val, transformers):
    """
    Reverse applied transformers on a value or list of values.

    This function iterates through a list of transformers and reverses
    them where possible. Currently supports:

    - "base64": Decodes a Base64-encoded string prefixed with 'base64:'.
    - "sha256": Logs a warning since SHA256 is irreversible.

    Args:
        val (str or list): The value or list of values to reverse-transform.
        transformers (list): List of transformers applied in order.

    Returns:
        str or list: The value(s) after reversing applicable transformers.

    Notes:
        - If 'val' is a list, each element is processed individually.
        - Invalid Base64 strings are returned unchanged.
        - Transformers are applied in the order given in the list.
    """
    def reverse_transformers(value, transformers):
        for transformer in transformers:
            if transformer == "base64":
                if isinstance(value, str):
                    value = base64.b64decode(value).decode("utf-8")
            elif transformer == "prefix|base64":
                if isinstance(value, str) and value.startswith("base64:"):
                    encoded_part = value[7:]
                    value = base64.b64decode(encoded_part).decode("utf-8")
                else:
                    mylog("none", ["[reverseTransformers] invalid base64 value format. Try re-saving Settings."])
            elif transformer == "sha256":
                mylog("none", ["[reverseTransformers] sha256 is irreversible"])
            # Add more transformer handling here if needed
        return value

    if isinstance(val, list):
        return [reverse_transformers(item, transformers) for item in val]
    else:
        return reverse_transformers(val, transformers)


# -------------------------------------------------------------------------------
# IP validation methods
# -------------------------------------------------------------------------------
# -------------------------------------------------------------------------------
def checkIPV4(ip):
    """Define a function to validate an Ip address"""
    ipRegex = r"^((25[0-5]|2[0-4][0-9]|1[0-9][0-9]|[1-9]?[0-9])\.){3}(25[0-5]|2[0-4][0-9]|1[0-9][0-9]|[1-9]?[0-9])$"

    if re.search(ipRegex, ip):
        return True
    else:
        return False


# -------------------------------------------------------------------------------
def check_IP_format(pIP):
    # check if TCP communication error ocurred
    if "communications error to" in pIP:
        return ""

    # Check IP format
    IPv4SEG = r"(?:25[0-5]|(?:2[0-4]|1{0,1}[0-9]){0,1}[0-9])"
    IPv4ADDR = r"(?:(?:" + IPv4SEG + r"\.){3,3}" + IPv4SEG + r")"
    IP = re.search(IPv4ADDR, pIP)

    # Return empty if not IP
    if IP is None:
        return ""

    # Return IP
    return IP.group(0)


# -------------------------------------------------------------------------------
# String manipulation methods
# -------------------------------------------------------------------------------


# -------------------------------------------------------------------------------
def generate_random_string(length):
    characters = string.ascii_letters + string.digits
    return "".join(random.choice(characters) for _ in range(length))


# -------------------------------------------------------------------------------
def extract_between_strings(text, start, end):
    start_index = text.find(start)
    end_index = text.find(end, start_index + len(start))
    if start_index != -1 and end_index != -1:
        return text[start_index + len(start) : end_index]
    else:
        return ""


# -------------------------------------------------------------------------------


def bytes_to_string(value):
    # if value is of type bytes, convert to string
    if isinstance(value, bytes):
        value = value.decode("utf-8")
    return value


# -------------------------------------------------------------------------------


def if_byte_then_to_str(input):
    if isinstance(input, bytes):
        input = input.decode("utf-8")
        input = bytes_to_string(re.sub(r"[^a-zA-Z0-9-_\s]", "", str(input)))
    return input


# -------------------------------------------------------------------------------
def hide_email(email):
    m = email.split("@")

    if len(m) == 2:
        return f"{m[0][0]}{'*' * (len(m[0]) - 2)}{m[0][-1] if len(m[0]) > 1 else ''}@{m[1]}"

    return email


# -------------------------------------------------------------------------------
def hide_string(input_string):
    if len(input_string) < 3:
        return input_string  # Strings with 2 or fewer characters remain unchanged
    else:
        return input_string[0] + "*" * (len(input_string) - 2) + input_string[-1]


# -------------------------------------------------------------------------------
def removeDuplicateNewLines(text):
    if "\n\n\n" in text:
        return removeDuplicateNewLines(text.replace("\n\n\n", "\n\n"))
    else:
        return text


# -------------------------------------------------------------------------------
def sanitize_string(input):
    if isinstance(input, bytes):
        input = input.decode("utf-8")
    input = bytes_to_string(re.sub(r"[^a-zA-Z0-9-_\s]", "", str(input)))
    return input


# -------------------------------------------------------------------------------
# Function to normalize the string and remove diacritics
def normalize_string(text):
    # Normalize the text to 'NFD' to separate base characters and diacritics
    if not isinstance(text, str):
        text = str(text)
    normalized_text = unicodedata.normalize("NFD", text)
    # Filter out diacritics and unwanted characters
    return "".join(c for c in normalized_text if unicodedata.category(c) != "Mn")


# ------------------------------------------------------------------------------
# MAC and IP helper methods
# -------------------------------------------------------------------------------

# -------------------------------------------------------------------------------------------
def generate_mac_links(html, deviceUrl):
    p = re.compile(r"(?:[0-9a-fA-F]:?){12}")

    MACs = re.findall(p, html)

    for mac in MACs:
        html = html.replace(
            "<td>" + mac + "</td>",
            '<td><a href="' + deviceUrl + mac + '">' + mac + "</a></td>",
        )

    return html


# -------------------------------------------------------------------------------
def extract_mac_addresses(text):
    mac_pattern = r"([0-9A-Fa-f]{2}[:-][0-9A-Fa-f]{2}[:-][0-9A-Fa-f]{2}[:-][0-9A-Fa-f]{2}[:-][0-9A-Fa-f]{2}[:-][0-9A-Fa-f]{2})"
    mac_addresses = re.findall(mac_pattern, text)
    return mac_addresses


# -------------------------------------------------------------------------------
def extract_ip_addresses(text):
    ip_pattern = r"\b(?:[0-9]{1,3}\.){3}[0-9]{1,3}\b"
    ip_addresses = re.findall(ip_pattern, text)
    return ip_addresses


# -------------------------------------------------------------------------------
# Helper function to determine if a MAC address is random
def is_random_mac(mac):
    """Determine if a MAC address is random, respecting user-defined prefixes not to mark as random."""

    # Validate input
    if not mac or len(mac) < 2:
        return False

    # Check if second character matches "2", "6", "A", "E" (case insensitive)
    is_random = mac[1].upper() in ["2", "6", "A", "E"]

    # Check against user-defined non-random MAC prefixes
    if is_random:
        not_random_prefixes = get_setting_value("UI_NOT_RANDOM_MAC")
        for prefix in not_random_prefixes:
            if mac.upper().startswith(prefix.upper()):
                is_random = False
                break
    return is_random


# -------------------------------------------------------------------------------
def count_children_by_parent_mac(devices):
    """Return {parentMac: childCount} for a device list, keyed by devParentMAC exactly
    as stored (already lowercased upstream by normalize_mac(), so no case-folding here)."""
    counts = {}
    for dev in devices:
        parent_mac = dev.get("devParentMAC", "").strip()
        if parent_mac:
            counts[parent_mac] = counts.get(parent_mac, 0) + 1
    return counts


# -------------------------------------------------------------------------------
# Function to convert IP to a long integer
def format_ip_long(ip_address):
    try:
        # Check if it's an IPv6 address
        if ":" in ip_address:
            ip = ipaddress.IPv6Address(ip_address)
        else:
            # Assume it's an IPv4 address
            ip = ipaddress.IPv4Address(ip_address)
        return int(ip)
    except ValueError:
        # Return a default error value if IP is invalid
        return -1


# -------------------------------------------------------------------------------
# JSON methods
# -------------------------------------------------------------------------------


# -------------------------------------------------------------------------------
def isJsonObject(value):
    return isinstance(value, dict)


# -------------------------------------------------------------------------------
def add_json_list(row, list):
    new_row = []
    for column in row:
        column = bytes_to_string(column)

        new_row.append(column)

    list.append(new_row)

    return list


# -------------------------------------------------------------------------------
# Checks if the object has a __dict__ attribute. If it does, it assumes that it's an instance of a class and serializes its attributes dynamically.
class NotiStrucEncoder(json.JSONEncoder):
    def default(self, obj):
        if hasattr(obj, "__dict__"):
            # If the object has a '__dict__', assume it's an instance of a class
            return obj.__dict__
        return super().default(obj)


# -------------------------------------------------------------------------------
# Get language strings from plugin JSON
def collect_lang_strings(json, pref, stringSqlParams):
    for prop in json["localized"]:
        for language_string in json[prop]:
            stringSqlParams.append(
                (
                    str(language_string["language_code"]),
                    str(pref + "_" + prop),
                    str(language_string["string"]),
                    "",
                )
            )

    return stringSqlParams


# -------------------------------------------------------------------------------
# Get the value from the buildtimestamp.txt and initialize it if missing
def getBuildTimeStampAndVersion():
    """
    Retrieves the build timestamp and version from files within the
    application directory. Initializes them if missing.

    Returns:
        tuple: (int buildTimestamp, str version)
    """
    files_defaults = [
        ('front/buildtimestamp.txt', '0'),
        ('.VERSION', 'unknown')
    ]

    results = []

    for filename, default in files_defaults:
        path = os.path.join(applicationPath, filename)
        if not os.path.exists(path):
            with open(path, 'w') as f:
                f.write(default)

        with open(path, 'r') as f:
            content = f.read().strip() or default
            # Convert buildtimestamp to int, leave version as string
            value = int(content) if filename.endswith('buildtimestamp.txt') else content
            results.append(value)

    return tuple(results)


# -------------------------------------------------------------------------------
def checkNewVersion():
    mylog("debug", ["[Version check] Checking if new version available"])

    buildTimestamp, _version = getBuildTimeStampAndVersion()

    try:
        response = requests.get(
            "https://api.github.com/repos/jokob-sk/NetAlertX/releases", timeout=5
        )
        response.raise_for_status()  # Raise an exception for HTTP errors
        text = response.text
    except requests.exceptions.RequestException:
        mylog("minimal", ["[Version check] ⚠ ERROR: Couldn't check for new release."])
        return False

    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        mylog("minimal", ["[Version check] ⚠ ERROR: Invalid JSON response from GitHub."])
        return False

    # make sure we received a valid response and not an API rate limit exceeded message
    if data and isinstance(data, list) and "published_at" in data[0]:
        dateTimeStr = data[0]["published_at"]
        releaseTimestamp = int(
            datetime.datetime.strptime(dateTimeStr, "%Y-%m-%dT%H:%M:%S%z").timestamp()
        )

        if releaseTimestamp > buildTimestamp + 600:
            mylog('none', ["[Version check] New version of the container available!"])
            return True
        else:
            mylog("none", ["[Version check] Running the latest version."])
    else:
        mylog("minimal", ["[Version check] ⚠ ERROR: Received unexpected response from GitHub."],)

    return False


# -------------------------------------------------------------------------------
class noti_obj:
    def __init__(self, json, text, html):
        self.json = json
        self.text = text
        self.html = html
