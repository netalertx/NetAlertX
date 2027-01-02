"""app.conf backup/restore: validate an uploaded backup against the
registered settings schema and, on success, write it atomically - the
Python-native replacement for the legacy PHP config-replace endpoint
(front/php/server/query_replace_config.php, since deleted).
"""

import ast
import json
import re
from pathlib import Path

import conf
import helper
from const import fullConfPath
from models.user_events_queue_instance import UserEventsQueueInstance
from utils.atomic_write import backup_existing_file, write_file_atomically, PublishedButNotSyncedError


class AppConfRestoreError(Exception):
    """Raised by restore_app_conf() when the uploaded content fails
    validation - the caller (the REST route) decides how to surface this;
    nothing is ever written to app.conf when this is raised."""


#: Horizontal whitespace is allowed around "=" - docs/SUBNETS.md's own
#: documented hand-edit format (SCAN_SUBNETS = [...]) and the real
#: shipped app.conf template's commented guidance both use it, and it's
#: valid Python syntax the backend loader (compile()/exec()) already
#: accepts unconditionally - requiring "=" immediately after the key
#: rejected a legitimate hand-edited export on re-import.
_APP_CONF_LINE_RE = re.compile(r'^([A-Za-z0-9_]+)[ \t]*=[ \t]*(.*)$')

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

    helper.registered_defaults_by_key() fills that gap: it reads every
    plugin's config.json directly, independent of which plugins are
    currently loaded. Its entries are applied first and conf.mySettings's
    own entries applied second (so conf.mySettings wins for whatever it
    does cover, since that's the live/authoritative value for an active
    setting) - the union of both is the real, complete set of keys a
    restore should accept.
    """
    schema = {}

    for key, (raw_set_type, _default) in helper.registered_defaults_by_key().items():
        try:
            type_obj = helper.parse_set_type_descriptor(raw_set_type)
        except (json.JSONDecodeError, TypeError):
            continue
        if isinstance(type_obj, dict) and "dataType" in type_obj:
            schema[key] = type_obj["dataType"]

    for entry in conf.mySettings:
        key = entry[0]
        raw_set_type = entry[3]
        try:
            type_obj = helper.parse_set_type_descriptor(raw_set_type)
        except (json.JSONDecodeError, TypeError):
            continue
        if isinstance(type_obj, dict) and "dataType" in type_obj:
            schema[key] = type_obj["dataType"]
    return schema


def export_app_conf():
    """Return app.conf's current raw bytes, for the config-backup download
    feature."""
    return Path(fullConfPath).read_bytes()


def restore_app_conf(uploaded_text):
    """Validate and, on success, atomically write `uploaded_text` as the new
    app.conf. Every non-comment, non-blank line must name a key that's
    currently registered (conf.mySettings), with no key repeated, and a
    value matching that key's exact registered dataType's shape - the
    literal inverse of saveSettings()'s own write branches
    (front/php/server/util.php). Rejects the whole restore, writing
    nothing, on the first problem found. A json-typed line (the only real
    case is __metadata, which nothing ever reads back - see
    loadSettingsSchema()'s own docstring on the PHP side) is always
    rejected outright, never silently dropped: a legitimate export
    (export_app_conf()) never emits one, so accepting and discarding it
    would be indistinguishable from writing it unexamined. The complete
    document must also compile() as valid Python source before anything
    is written, independent of the per-line checks above (which only
    inspect a line once it's recognized as a setting assignment, not a
    line that strips to blank or starts with "#"). On success, writes
    atomically and queues a backend restart, since a full app.conf
    replacement can change anything a single settings save can (e.g.
    LOADED_PLUGINS, CORS_ORIGINS) - still queued even when the write
    itself only partially succeeds (PublishedButNotSyncedError), since
    the file already holds the new content by then.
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

    if not seen_keys:
        # A fully empty upload, or one made up entirely of blank/comment
        # lines, reaches here having validated nothing and rejected
        # nothing - every line was individually legitimate. Without this
        # check it would overwrite a real, populated app.conf with one
        # holding zero settings, since the write below has no way to
        # tell "intentionally empty" from "nothing worth restoring" on
        # its own.
        raise AppConfRestoreError("the uploaded content has no settings to restore")

    # The per-line loop above only validates lines it recognizes as a
    # setting assignment - a line that strips to "" (e.g. one containing
    # only a non-breaking space, U+00A0, which has the Unicode
    # White_Space property Python's default str.strip() honors) or starts
    # with "#" is treated as blank/comment and never inspected further,
    # even though compile() (read_config_file(), used on every later
    # config load) rejects a literal U+00A0 with a SyntaxError and a NUL
    # byte anywhere in the source (even inside what looks like a comment)
    # unconditionally. Compiling the complete document - without
    # executing it - here closes that gap: an accepted restore can never
    # leave app.conf in a state the next config load can't parse, a
    # strictly different class of defect than the per-line dataType
    # checks above (which wouldn't suspect a line that never reaches the
    # per-key branch at all).
    try:
        compile(uploaded_text, "<app.conf restore>", "exec")
    except (SyntaxError, ValueError, MemoryError, RecursionError) as e:
        raise AppConfRestoreError(f"the uploaded content is not valid Python source: {e}")

    # Backed up before the replace, not as part of write_file_atomically()'s
    # own crash-safety guarantee (already covered - the existing file is
    # left untouched if the write itself fails) but so an admin can
    # manually recover the previous app.conf after a restore that
    # succeeded but turns out to be unwanted - the same artifact the
    # legacy query_replace_config.php endpoint (since removed) always
    # left behind before every overwrite.
    backup_existing_file(fullConfPath)

    try:
        # No explicit mode - preserves the existing app.conf's own
        # mode/owner/group (see write_file_atomically()'s own docstring).
        # A forced 0o600 here would silently lock PHP-FPM out of reading
        # app.conf on the bare-metal Debian/Ubuntu installers, which run
        # it as a different user (www-data) than the Python backend
        # (root) and deliberately chgrp the config directory to www-data
        # so PHP can read it.
        write_file_atomically(fullConfPath, uploaded_text)
    except PublishedButNotSyncedError as e:
        # os.replace() itself already succeeded here - app.conf genuinely
        # holds the new content, so the restart must still be queued
        # (startup-only settings like CORS_ORIGINS need it to take effect,
        # same as any other successful restore) even though this call
        # still raises, reporting the durability problem as its own
        # distinct outcome rather than silently treating it as either a
        # plain success or a rejected-nothing-written restore.
        restart_error = _queue_restart_backend()
        if restart_error is not None:
            raise AppConfRestoreError(
                f"app.conf was written but could not be synced to disk durably ({e}), "
                f"and scheduling the backend restart also failed: {restart_error}"
            )
        raise AppConfRestoreError(f"app.conf was written but could not be synced to disk durably: {e}")

    restart_error = _queue_restart_backend()
    if restart_error is not None:
        # The file is already restored at this point (the write above
        # succeeded) - this only means the automatic restart didn't get
        # scheduled, not that the restore itself failed. Surfaced as its
        # own distinct outcome so a caller doesn't read "success" and
        # assume the backend will pick up the change on its own.
        raise AppConfRestoreError(
            f"app.conf was restored, but scheduling the backend restart failed: {restart_error}"
        )


def _queue_restart_backend():
    """Attempt to enqueue a backend restart; returns None on success, or
    an error string describing why the enqueue itself failed."""
    queued, queue_message = UserEventsQueueInstance().add_event("cron_restart_backend")
    return None if queued else queue_message
