"""Regression tests for server/helper.py's export_app_conf()/restore_app_conf() -
the Python-native replacement for front/php/server/query_config.php's and
query_replace_config.php's own unvalidated app.conf export/restore.
restore_app_conf() validates every line against conf.mySettings's own
registered dataType before writing anything, the same way
front/php/server/util.php's saveSettings() validates a settings-save
request - just against a whole file instead of a POST body.
"""

import json
import os

import pytest

import helper as helper_module
import conf
from helper import AppConfRestoreError, export_app_conf, restore_app_conf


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
    monkeypatch.setattr(helper_module, "fullConfPath", str(app_conf_path))
    monkeypatch.setattr(conf, "mySettings", list(REAL_SCHEMA_SETTINGS), raising=False)

    queued = []
    monkeypatch.setattr(
        helper_module.UserEventsQueueInstance,
        "add_event",
        lambda self, action: queued.append(action) or (True, "ok"),
    )
    yield app_conf_path, queued


def test_export_returns_the_current_app_conf_bytes(_stub_environment):
    app_conf_path, _queued = _stub_environment
    app_conf_path.write_text("TIMEZONE='UTC'\nA=1\n")
    assert export_app_conf() == b"TIMEZONE='UTC'\nA=1\n"


def test_restore_rejects_an_injection_attempt(_stub_environment):
    app_conf_path, queued = _stub_environment
    original = app_conf_path.read_text()
    payload = "__import__('os').system('id')"
    with pytest.raises(AppConfRestoreError):
        restore_app_conf(f"ATTACK_KEY={payload}\n")
    assert app_conf_path.read_text() == original
    assert queued == []


def test_restore_rejects_an_unregistered_key(_stub_environment):
    app_conf_path, queued = _stub_environment
    original = app_conf_path.read_text()
    with pytest.raises(AppConfRestoreError, match="NOT_REGISTERED is not a registered setting"):
        restore_app_conf("NOT_REGISTERED='whatever'\n")
    assert app_conf_path.read_text() == original
    assert queued == []


def test_restore_rejects_a_duplicate_key(_stub_environment):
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
    with pytest.raises(AppConfRestoreError, match="A_KEY__metadata cannot be restored"):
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
    app_conf_path, queued = _stub_environment
    restore_app_conf("# a comment\n\nS_KEY='hello'\n   \n# another\n")
    assert "S_KEY='hello'" in app_conf_path.read_text()
    assert queued == ["cron_restart_backend"]


def test_restore_rejects_a_line_with_no_equals_sign(_stub_environment):
    app_conf_path, queued = _stub_environment
    original = app_conf_path.read_text()
    with pytest.raises(AppConfRestoreError):
        restore_app_conf("this is not a setting line\n")
    assert app_conf_path.read_text() == original
    assert queued == []


def test_restore_write_failure_leaves_the_original_untouched_and_no_orphan_temp(_stub_environment, monkeypatch):
    app_conf_path, queued = _stub_environment
    original = app_conf_path.read_text()

    def _boom(*args, **kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(helper_module, "write_file_atomically", _boom)

    with pytest.raises(OSError):
        restore_app_conf("S_KEY='hello'\n")

    assert app_conf_path.read_text() == original
    assert queued == []
    assert os.listdir(app_conf_path.parent) == ["app.conf"]
