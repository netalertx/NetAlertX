"""
Tests for server/logger.py's file_print() - stdout can legitimately have its
reader go away mid-run (a closed docker-logs pipe, a supervisor restart),
and print() raising BrokenPipeError must not be allowed to crash the whole
process over a non-essential stdout echo (the real log-persistence path is
the file write via log_writer()'s queue, not this mirror).
"""

import os
import sys
import builtins
import logging
from unittest.mock import MagicMock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "server"))

import logger as logger_mod  # noqa: E402

import pytest  # noqa: E402


def _snapshot_logger_state() -> dict:
    """Capture the process-wide logger globals Logger()/setup_logging() mutate -
    currentLevel and conf.LOG_LEVEL are set together by Logger.__init__, so a
    restore that only covers one of them still leaks the other across tests."""
    root_logger = logging.getLogger()
    return {
        "handlers": list(root_logger.handlers),
        "level": root_logger.level,
        "current_level": logger_mod.currentLevel,
        "conf_log_level": logger_mod.conf.LOG_LEVEL,
    }


def _restore_logger_state(snapshot: dict) -> None:
    root_logger = logging.getLogger()
    root_logger.handlers = snapshot["handlers"]
    root_logger.setLevel(snapshot["level"])
    logger_mod.currentLevel = snapshot["current_level"]
    logger_mod.conf.LOG_LEVEL = snapshot["conf_log_level"]


@pytest.fixture(autouse=True)
def _restore_logger_global_state():
    """Restore the snapshotted logger globals after each test so these tests
    can't leak state into any other test file collected in the same pytest
    session."""
    snapshot = _snapshot_logger_state()
    try:
        yield
    finally:
        _restore_logger_state(snapshot)


def test_restoring_a_snapshot_also_restores_conf_log_level():
    """Regression guard for the fixture above: currentLevel and conf.LOG_LEVEL
    are set together by Logger.__init__ (see server/logger.py), so a snapshot/
    restore that only covers currentLevel still leaks conf.LOG_LEVEL to the
    next test file collected in the same pytest session."""
    logger_mod.conf.LOG_LEVEL = "sentinel-original-value"
    snapshot = _snapshot_logger_state()

    logger_mod.Logger("debug")
    assert logger_mod.conf.LOG_LEVEL == "debug"

    _restore_logger_state(snapshot)
    assert logger_mod.conf.LOG_LEVEL == "sentinel-original-value"


def test_invalid_log_level_does_not_downgrade_existing_valid_level():
    """An invalid/empty LOG_LEVEL (what get_setting_value returns before
    settings have loaded - e.g. a plugin subprocess reading a table_settings
    .json that isn't written yet) must not silently latch currentLevel to
    'none' and silence every mylog() call for the rest of the process - it
    should keep whatever valid level was already active."""
    logger_mod.currentLevel = "debug"

    logger_mod.Logger("")

    assert logger_mod.currentLevel == "debug"


def test_valid_log_level_still_updates_current_level():
    """Regression guard: the fix for the above must not stop a genuinely
    valid new LOG_LEVEL from taking effect."""
    logger_mod.currentLevel = "verbose"

    logger_mod.Logger("debug")

    assert logger_mod.currentLevel == "debug"


def test_isAbove_reflects_a_later_currentLevel_update_not_a_construction_time_snapshot():
    """Regression for the SYNC plugin notification-spam bug: a module-level
    Logger instance built during startup, before settings have actually
    loaded (table_settings.json lives on ephemeral tmpfs and doesn't exist
    yet at that point - e.g. server/api_server/sync_endpoint.py's own
    module-level `lggr = Logger(get_setting_value('LOG_LEVEL'))`), gets an
    invalid/empty LOG_LEVEL input. Per
    test_invalid_log_level_does_not_downgrade_existing_valid_level above,
    that correctly keeps whatever currentLevel already was at that point -
    conf.py's hardcoded "verbose" baseline, since nothing valid has loaded
    yet. Later in the same startup sequence, plugin_manager's own
    Logger(get_setting_value("LOG_LEVEL")) construction (server/plugin.py)
    correctly updates currentLevel to the user's real setting once settings
    have actually loaded. mylog() re-reads currentLevel fresh on every call
    and picks this up correctly; isAbove() did not - it trusted its own
    construction-time self.setLvl snapshot, so any long-lived instance built
    during the early race stayed frozen at the stale level for the rest of
    the process's life, regardless of what the user configures afterward."""
    logger_mod.currentLevel = "verbose"  # conf.py's hardcoded baseline pre-settings-load
    stale_instance = logger_mod.Logger("")  # get_setting_value() pre-importConfigs()

    # Later in startup, a different Logger construction (plugin_manager's own)
    # correctly learns the user's real setting.
    logger_mod.Logger("minimal")

    assert not stale_instance.isAbove("verbose"), (
        "a Logger instance built before settings loaded must reflect a later, "
        "correct currentLevel update - not stay frozen at its construction-time "
        "snapshot for the rest of the process's life"
    )


def test_none_level_blocks_root_logger_for_third_party_loggers(monkeypatch):
    """LOG_LEVEL='none' (including the invalid-input fallback when there is
    no prior valid level) must actually block third-party library logging
    (urllib3, werkzeug) from reaching app.log, not let it through. NOTSET on
    the *root* logger means 'no threshold configured' (allow everything,
    since there's no parent to defer to) rather than 'disabled' - setting
    the root level to NOTSET for 'none' fails open instead of closed."""
    fake_queue = MagicMock()
    monkeypatch.setattr(logger_mod, "log_queue", fake_queue)

    logger_mod.Logger("none")

    third_party_logger = logging.getLogger("urllib3")
    third_party_logger.warning("Starting new HTTPS connection")

    fake_queue.put.assert_not_called()


def test_file_print_survives_broken_pipe_on_stdout(monkeypatch):
    """A BrokenPipeError from print() must not propagate - logging.log()
    (and therefore the file-backed log queue) must still have run."""
    def raising_print(*args, **kwargs):
        raise BrokenPipeError(32, "Broken pipe")
    monkeypatch.setattr(builtins, "print", raising_print)

    fake_log = MagicMock()
    fake_start_writer = MagicMock()
    monkeypatch.setattr(logger_mod.logging, "log", fake_log)
    monkeypatch.setattr(logger_mod, "start_log_writer_thread", fake_start_writer)

    logger_mod.file_print("some message")

    fake_log.assert_called_once()
    fake_start_writer.assert_called_once()


def test_file_print_normal_path_unaffected(monkeypatch):
    """Regression guard: normal (non-broken-pipe) stdout output must still
    happen - this isn't a blanket print() suppression."""
    printed = []
    monkeypatch.setattr(builtins, "print", lambda *a, **kw: printed.append(a))
    monkeypatch.setattr(logger_mod, "start_log_writer_thread", lambda: None)

    logger_mod.file_print("some message")

    assert len(printed) == 1
    assert "some message" in printed[0][0]


def test_file_print_other_oserror_still_propagates(monkeypatch):
    """Only a broken pipe is swallowed - a different OSError (a real,
    unexpected failure) must still surface rather than being silently lost."""
    def raising_print(*args, **kwargs):
        raise OSError(5, "Input/output error")
    monkeypatch.setattr(builtins, "print", raising_print)
    monkeypatch.setattr(logger_mod, "start_log_writer_thread", lambda: None)

    try:
        logger_mod.file_print("some message")
        assert False, "expected OSError to propagate"
    except OSError as e:
        assert e.errno == 5
