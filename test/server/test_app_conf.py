"""Regression tests for server/app_conf.py's
export_app_conf()/restore_app_conf(). restore_app_conf() validates every
line against conf.mySettings's own registered dataType before writing
anything, the same way front/php/server/util.php's saveSettings()
validates a settings-save request - just against a whole file instead of
a POST body.
"""

import json
import os

import pytest

import app_conf as app_conf_module
import helper as helper_module
import conf
from app_conf import AppConfRestoreError, export_app_conf, restore_app_conf
from utils.atomic_write import PublishedButNotSyncedError


def _set_type(data_type):
    """Minimal, valid setType JSON string for data_type - enough shape for
    restore_app_conf()'s own schema-building, not a full real descriptor."""
    return json.dumps({"dataType": data_type, "elements": [{"elementType": "input"}]})


REAL_SCHEMA_SETTINGS = [
    ("S_KEY", "name", "desc", _set_type("string"), "options", "x", "group", "[]", 0),
    ("I_KEY", "name", "desc", _set_type("integer"), "options", 1, "group", "[]", 0),
    ("B_KEY", "name", "desc", _set_type("boolean"), "options", True, "group", "[]", 0),
    ("N_KEY", "name", "desc", _set_type("none"), "options", "", "group", "[]", 0),
    ("A_KEY", "name", "desc", _set_type("array"), "options", [], "group", "[]", 0),
    ("A_KEY__metadata", "metadata name", "metadata desc", _set_type("json"), "[]", "{}", "group", "[]", 0),
]


@pytest.fixture(autouse=True)
def _stub_environment(tmp_path, monkeypatch):
    """Point fullConfPath at a scratch file, register a realistic schema
    (one setting per real dataType plus a __metadata entry) in
    conf.mySettings, and stub the backend-restart queue call so tests never
    touch the real execution_queue.log."""
    app_conf_path = tmp_path / "app.conf"
    app_conf_path.write_text("TIMEZONE='UTC'\n")
    monkeypatch.setattr(app_conf_module, "fullConfPath", str(app_conf_path))
    monkeypatch.setattr(conf, "mySettings", list(REAL_SCHEMA_SETTINGS), raising=False)

    queued = []
    monkeypatch.setattr(
        app_conf_module.UserEventsQueueInstance,
        "add_event",
        lambda self, action: queued.append(action) or (True, "ok"),
    )
    yield app_conf_path, queued


def test_export_returns_the_current_app_conf_bytes(_stub_environment):
    """export_app_conf() returns fullConfPath's current content, unchanged."""
    app_conf_path, _queued = _stub_environment
    app_conf_path.write_text("TIMEZONE='UTC'\nA=1\n")
    assert export_app_conf() == b"TIMEZONE='UTC'\nA=1\n"


def test_restore_rejects_an_injection_attempt(_stub_environment):
    """A value that's a call expression, not a Python literal, is rejected
    outright by ast.literal_eval() - nothing is written."""
    app_conf_path, queued = _stub_environment
    original = app_conf_path.read_text()
    payload = "__import__('os').system('id')"
    with pytest.raises(AppConfRestoreError):
        restore_app_conf(f"ATTACK_KEY={payload}\n")
    assert app_conf_path.read_text() == original
    assert queued == []


def test_restore_rejects_an_unregistered_key(_stub_environment):
    """A key with no entry in the registered schema rejects the whole
    restore, not just that line."""
    app_conf_path, queued = _stub_environment
    original = app_conf_path.read_text()
    with pytest.raises(AppConfRestoreError, match="NOT_REGISTERED is not a registered setting"):
        restore_app_conf("NOT_REGISTERED='whatever'\n")
    assert app_conf_path.read_text() == original
    assert queued == []


def test_restore_rejects_a_duplicate_key(_stub_environment):
    """Two lines for the same key reject the whole restore, even if both
    are independently valid - a legitimate export never duplicates one."""
    app_conf_path, queued = _stub_environment
    original = app_conf_path.read_text()
    with pytest.raises(AppConfRestoreError, match="S_KEY appears more than once"):
        restore_app_conf("S_KEY='a'\nS_KEY='b'\n")
    assert app_conf_path.read_text() == original
    assert queued == []


def test_restore_rejects_a_metadata_json_line(_stub_environment):
    """A __metadata (json-typed) line must reject the whole restore outright
    - a legitimate export never emits one (see export_app_conf()/
    saveSettings()'s own never-persist rule), so accepting and silently
    dropping it would be indistinguishable from writing it unexamined."""
    app_conf_path, queued = _stub_environment
    original = app_conf_path.read_text()
    with pytest.raises(AppConfRestoreError, match="A_KEY__metadata's value is not valid for its registered type"):
        restore_app_conf('A_KEY__metadata={"dataType": "string"}\n')
    assert app_conf_path.read_text() == original
    assert queued == []


@pytest.mark.parametrize(("key", "valid_value"), [
    ("S_KEY", "'hello'"),
    ("I_KEY", "250"),
    ("B_KEY", "True"),
    ("N_KEY", "''"),
    ("A_KEY", "['a','b']"),
])
def test_restore_accepts_every_registered_datatype(_stub_environment, key, valid_value):
    """A legitimately-shaped value for every real dataType is accepted and
    written, and queues the backend restart."""
    app_conf_path, queued = _stub_environment
    restore_app_conf(f"{key}={valid_value}\n")
    assert f"{key}={valid_value}" in app_conf_path.read_text()
    assert queued == ["cron_restart_backend"]


@pytest.mark.parametrize(("key", "bad_value"), [
    ("S_KEY", "hello"),            # missing quotes
    ("I_KEY", "not_a_number"),
    ("B_KEY", "true"),             # wrong case - writer always emits True/False
    ("N_KEY", "'x'"),              # none must be exactly ''
    ("A_KEY", "[a,b]"),            # unquoted elements
])
def test_restore_rejects_malformed_value_per_datatype(_stub_environment, key, bad_value):
    """A value that's syntactically close but wrong for its key's
    registered dataType is rejected, nothing written."""
    app_conf_path, queued = _stub_environment
    original = app_conf_path.read_text()
    with pytest.raises(AppConfRestoreError):
        restore_app_conf(f"{key}={bad_value}\n")
    assert app_conf_path.read_text() == original
    assert queued == []


def test_restore_rejects_an_unescaped_quote_breakout_attempt(_stub_environment):
    """A literal "'" inside a string value would close the Python literal
    early if accepted - encode_python_string()'s own writer never produces
    one (it substitutes {s-quote} instead), so a restore payload containing
    one is never legitimate."""
    app_conf_path, queued = _stub_environment
    original = app_conf_path.read_text()
    with pytest.raises(AppConfRestoreError):
        restore_app_conf("S_KEY='a'; __import__('os').system('id'); x='b'\n")
    assert app_conf_path.read_text() == original
    assert queued == []


def test_restore_rejects_a_trailing_backslash_that_would_absorb_the_closing_quote(_stub_environment):
    """A value ending in an odd number of backslashes would "absorb" the
    closing quote wrapped around it as an escaped-quote character instead
    of a terminator, letting the Python literal run past where it should
    end - encode_python_string()'s own universal backslash-doubling never
    produces this shape, so it's never a legitimate restore payload."""
    app_conf_path, queued = _stub_environment
    original = app_conf_path.read_text()
    with pytest.raises(AppConfRestoreError):
        restore_app_conf("S_KEY='trail\\'\n")
    assert app_conf_path.read_text() == original
    assert queued == []


def test_restore_accepts_a_real_legitimately_exported_backup_unchanged(_stub_environment):
    """Export the live app.conf, then restore that exact content back -
    the round-trip Goal: a legitimate export is always a legitimate restore."""
    app_conf_path, queued = _stub_environment
    restore_app_conf("S_KEY='hello'\nI_KEY=42\nB_KEY=False\nN_KEY=''\nA_KEY=['x','y']\n")
    exported = export_app_conf()
    queued.clear()

    restore_app_conf(exported.decode())

    assert export_app_conf() == exported
    assert queued == ["cron_restart_backend"]


def test_restore_ignores_blank_lines_and_comments(_stub_environment):
    """Blank lines and "#"-prefixed comment lines pass through without
    being treated as settings at all."""
    app_conf_path, queued = _stub_environment
    restore_app_conf("# a comment\n\nS_KEY='hello'\n   \n# another\n")
    assert "S_KEY='hello'" in app_conf_path.read_text()
    assert queued == ["cron_restart_backend"]


def test_restore_rejects_an_empty_upload(_stub_environment):
    """An empty upload must never silently wipe the existing app.conf -
    with zero settings lines, the per-line loop finds nothing to
    validate and nothing to object to, so without an explicit check a
    blank upload would overwrite a real, populated config with nothing
    at all."""
    app_conf_path, queued = _stub_environment
    original = app_conf_path.read_text()
    with pytest.raises(AppConfRestoreError):
        restore_app_conf("")
    assert app_conf_path.read_text() == original
    assert queued == []


def test_restore_rejects_a_comments_only_upload(_stub_environment):
    """Same destructive-wipe risk as a fully empty upload above, but via
    blank lines and comments only - every line is individually
    legitimate (that's exactly what
    test_restore_ignores_blank_lines_and_comments asserts), but zero
    real settings lines means there is nothing to restore, and accepting
    it would replace a real config with an effectively empty one."""
    app_conf_path, queued = _stub_environment
    original = app_conf_path.read_text()
    with pytest.raises(AppConfRestoreError):
        restore_app_conf("# a comment\n\n   \n# another\n")
    assert app_conf_path.read_text() == original
    assert queued == []


def test_restore_accepts_horizontal_whitespace_around_the_equals_sign(_stub_environment):
    """docs/SUBNETS.md's own documented hand-edit format
    (`SCAN_SUBNETS = [...]`) and the real shipped app.conf template's own
    commented guidance both use spaces around "=" - valid Python syntax
    the backend loader (compile()/exec()) already accepts unconditionally,
    but the line regex used to require "=" immediately after the key with
    no whitespace, rejecting a legitimate hand-edited export on
    re-import."""
    app_conf_path, queued = _stub_environment
    restore_app_conf("S_KEY = 'hello'\n")
    assert "S_KEY = 'hello'" in app_conf_path.read_text()
    assert queued == ["cron_restart_backend"]


def test_restore_rejects_a_non_breaking_space_line_that_would_break_the_next_config_load(_stub_environment):
    """A line containing only a non-breaking space (U+00A0) strips to ""
    with Python's default str.strip() (NBSP has the Unicode White_Space
    property), so the blank-line check treated it as empty and let it
    through unvalidated - but compile() (helper.py's own
    read_config_file(), used on every subsequent config load) rejects a
    literal U+00A0 with a SyntaxError, so an accepted restore could break
    the very next time app.conf is read."""
    app_conf_path, queued = _stub_environment
    original = app_conf_path.read_text()
    with pytest.raises(AppConfRestoreError):
        restore_app_conf("S_KEY='hello'\n \n")
    assert app_conf_path.read_text() == original
    assert queued == []


def test_restore_rejects_a_null_byte_inside_a_comment_line(_stub_environment):
    """compile() rejects a NUL byte anywhere in the source, even inside
    what looks like a "#"-prefixed comment line - the per-line loop here
    only ever inspects a comment line's leading "#", never its content,
    so a NUL embedded later in the same line previously sailed through
    unvalidated."""
    app_conf_path, queued = _stub_environment
    original = app_conf_path.read_text()
    with pytest.raises(AppConfRestoreError):
        restore_app_conf("S_KEY='hello'\n# comment\x00with a null byte\n")
    assert app_conf_path.read_text() == original
    assert queued == []


def test_restore_queues_the_restart_when_the_write_publishes_but_does_not_sync_durably(_stub_environment, monkeypatch):
    """A PublishedButNotSyncedError means os.replace() itself already
    succeeded - app.conf genuinely holds the new content - so the restart
    must still be queued (startup-only settings like CORS_ORIGINS need it
    to take effect, same as any other successful restore), while the
    durability problem is still surfaced as a distinct failure rather
    than silently treated as an ordinary success."""
    app_conf_path, queued = _stub_environment

    def _published_but_not_synced(*args, **kwargs):
        """Simulate write_file_atomically() actually publishing the file
        (for real, since restore_app_conf() doesn't inspect the write's
        own side effect here - only the raised exception matters) before
        raising the durability-only error."""
        app_conf_path.write_text("S_KEY='hello'\n")
        raise PublishedButNotSyncedError("directory fsync failed")

    monkeypatch.setattr(app_conf_module, "write_file_atomically", _published_but_not_synced)

    with pytest.raises(AppConfRestoreError, match="synced to disk durably"):
        restore_app_conf("S_KEY='hello'\n")

    assert queued == ["cron_restart_backend"]


def test_restore_rejects_a_line_with_no_equals_sign(_stub_environment):
    """A non-blank, non-comment line that isn't a key=value assignment at
    all is rejected outright."""
    app_conf_path, queued = _stub_environment
    original = app_conf_path.read_text()
    with pytest.raises(AppConfRestoreError):
        restore_app_conf("this is not a setting line\n")
    assert app_conf_path.read_text() == original
    assert queued == []


def test_restore_accepts_the_real_shipped_app_conf_templates_own_formatting(_stub_environment):
    """The real shipped app.conf template
    (install/production-filesystem/data/config/app.conf) has array values
    with spaces between elements and a string value followed by an inline
    Python comment on the same line - both legitimate Python syntax that a
    hand-rolled shape-matching regex (the first implementation of this
    validator) rejected outright, breaking the export-then-restore round
    trip for a real production file. ast.literal_eval() accepts both
    natively, since it uses the real Python grammar."""
    app_conf_path, queued = _stub_environment
    restore_app_conf("A_KEY=['x', 'y', 'z']\nS_KEY='disabled'  # use 'on_notification' to enable\n")
    source = app_conf_path.read_text()
    assert "A_KEY=['x', 'y', 'z']" in source
    assert "S_KEY='disabled'  # use 'on_notification' to enable" in source
    assert queued == ["cron_restart_backend"]


@pytest.mark.parametrize(("key", "syntactically_invalid_value"), [
    ("I_KEY", "01"),
    ("S_KEY", r"'\x'"),
])
def test_restore_rejects_a_value_that_is_not_valid_python_syntax(_stub_environment, key, syntactically_invalid_value):
    """A leading-zero integer literal and a truncated \\x escape both look
    plausible to a shape-only check but are not valid Python syntax - if
    either reached app.conf, the next time it's compile()'d (helper.py's
    own read_config_file()) would raise a SyntaxError and prevent the
    backend from loading its configuration at all. ast.literal_eval() uses
    the real Python grammar, so it rejects both the same way compile()
    would."""
    app_conf_path, queued = _stub_environment
    original = app_conf_path.read_text()
    with pytest.raises(AppConfRestoreError):
        restore_app_conf(f"{key}={syntactically_invalid_value}\n")
    assert app_conf_path.read_text() == original
    assert queued == []


def test_restore_rejects_a_bare_carriage_return_line_ending(_stub_environment):
    """Splitting only on "\\n" lets a bare "\\r" (no paired "\\n") merge an
    unvalidated assignment into whatever text precedes it on the same
    "\\n"-delimited chunk - e.g. a chunk that starts with "#" (treated as a
    comment and skipped entirely here) but contains a real assignment after
    an embedded "\\r". Python's own universal-newline handling treats "\\r"
    as a real line break when app.conf is next compile()'d, so that
    assignment would execute as its own statement despite never passing
    through this per-line validation loop. Rejected outright rather than
    silently normalized, so the bytes written always match what was
    validated."""
    app_conf_path, queued = _stub_environment
    original = app_conf_path.read_text()
    with pytest.raises(AppConfRestoreError, match="plain"):
        restore_app_conf("# backup\rNOT_REGISTERED=True\n")
    assert app_conf_path.read_text() == original
    assert queued == []


def test_restore_surfaces_a_failed_restart_enqueue_but_the_file_is_already_restored(_stub_environment, monkeypatch):
    """add_event() can itself fail (e.g. the execution queue log can't be
    written) and returns (False, message) rather than raising - ignoring
    that result would report a successful restore without ever scheduling
    the backend restart a full app.conf replacement requires. The write
    itself already succeeded by this point, so this must surface as a
    distinct, explicit failure - not the same "nothing was written"
    contract AppConfRestoreError carries for every validation rejection
    above."""
    app_conf_path, queued = _stub_environment
    monkeypatch.setattr(
        app_conf_module.UserEventsQueueInstance,
        "add_event",
        lambda self, action: (False, "queue log is not writable"),
    )

    with pytest.raises(AppConfRestoreError, match="restored.*restart.*failed"):
        restore_app_conf("S_KEY='hello'\n")

    assert "S_KEY='hello'" in app_conf_path.read_text()


def test_restore_accepts_a_setting_belonging_to_a_currently_disabled_plugin(_stub_environment, monkeypatch):
    """conf.mySettings only covers core settings and currently-loaded
    plugins - server/initialise.py's importConfigs() never calls ccd() for
    a plugin that's both absent from LOADED_PLUGINS and has its own RUN
    setting at "disabled". A real app.conf backup still legitimately
    contains such a plugin's settings (confirmed in the real shipped
    install/production-filesystem/data/config/app.conf: WEBHOOK_RUN is
    present and disabled while WEBHOOK is absent from LOADED_PLUGINS) - a
    restore must accept restoring that exact, unchanged value, not reject
    it as an unregistered key just because the plugin happens to be off."""
    app_conf_path, queued = _stub_environment

    # DISABLED_KEY stands in for a disabled plugin's own setting - present
    # in the config.json-derived registry (helper.registered_defaults_by_key())
    # but deliberately absent from conf.mySettings (the fixture's own
    # REAL_SCHEMA_SETTINGS), mirroring exactly what importConfigs() does
    # for a real disabled plugin.
    monkeypatch.setattr(
        helper_module,
        "registered_defaults_by_key",
        lambda: {"DISABLED_KEY": (_set_type("string"), "")},
    )

    restore_app_conf("DISABLED_KEY='still disabled'\n")

    assert "DISABLED_KEY='still disabled'" in app_conf_path.read_text()
    assert queued == ["cron_restart_backend"]


def test_restore_write_failure_leaves_the_original_untouched_and_no_orphan_temp(_stub_environment, monkeypatch):
    """A failed write leaves app.conf itself untouched and no orphaned
    write_file_atomically() temp file - backup_existing_file() still
    runs (it happens before the write attempt, matching the legacy
    query_replace_config.php's own backup-then-write ordering), so
    app.conf.bak is expected here too, not absent."""
    app_conf_path, queued = _stub_environment
    original = app_conf_path.read_text()

    def _boom(*args, **kwargs):
        """Simulate write_file_atomically() itself failing."""
        raise OSError("disk full")

    monkeypatch.setattr(app_conf_module, "write_file_atomically", _boom)

    with pytest.raises(OSError):
        restore_app_conf("S_KEY='hello'\n")

    assert app_conf_path.read_text() == original
    assert queued == []
    assert sorted(os.listdir(app_conf_path.parent)) == ["app.conf", "app.conf.bak"]


def test_restore_backs_up_the_existing_app_conf_before_replacing_it(_stub_environment):
    """A successful restore leaves the previous app.conf content
    recoverable at app.conf.bak, matching the legacy
    query_replace_config.php endpoint's (since removed) own
    always-backup-before-overwrite behavior - a manual-recovery
    artifact, independent of write_file_atomically()'s own crash-safety
    guarantee."""
    app_conf_path, queued = _stub_environment
    original = app_conf_path.read_text()

    restore_app_conf("S_KEY='hello'\n")

    backup_path = app_conf_path.parent / "app.conf.bak"
    assert backup_path.read_text() == original
