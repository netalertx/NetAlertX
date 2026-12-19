"""
Tests for the rows execute_plugin() builds from a "script" plugin's result file.

A line has 9, 13 or 27 columns (27 = the 13 plus the fourteen ScanFields
values, in SCAN_FIELDS_NAMES order). Whatever the length, the event tuple handed
on to process_plugin_events() must be one plugin_object_class can read: 19 base
values, then the 14 scan values - and one 27-column line must not cost the other
lines of the same file their import.
"""

import os
import sys
from types import SimpleNamespace

import pytest

INSTALL_PATH = os.getenv("NETALERTX_APP", "/app")
sys.path.extend([f"{INSTALL_PATH}/server/plugins", f"{INSTALL_PATH}/server"])
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import plugin  # noqa: E402
from plugin import execute_plugin, plugin_object_class  # noqa: E402
from plugin_helper import SCAN_FIELDS_NAMES  # noqa: E402
from db_test_helpers import (  # noqa: E402
    PLUGIN_RESULT_BASE_ROW as _BASE,
    PLUGIN_RESULT_HELP_VALUES as _HELP,
    PLUGIN_RESULT_SCAN_VALUES as _SCAN,
)

PREFIX = "TESTSCR"
SCAN_COUNT = len(SCAN_FIELDS_NAMES)


def _plugin_dict():
    return {
        "unique_prefix": PREFIX,
        "data_source": "script",
        "settings": [
            {"function": "CMD", "value": "echo ok"},
            {"function": "WATCH", "value": ["watchedValue1"]},
        ],
    }


@pytest.fixture
def run_script_plugin(monkeypatch, tmp_path):
    """Write the given lines as the plugin's result file, run execute_plugin() and return the event tuples."""
    calls = []
    (tmp_path / "plugins").mkdir()

    monkeypatch.setattr(plugin, "logPath", str(tmp_path))
    monkeypatch.setattr(plugin, "run_plugin", lambda *a, **kw: "ok")
    monkeypatch.setattr(plugin, "process_plugin_events", lambda db, plg, params, **kw: calls.append(list(params)))
    monkeypatch.setattr(plugin, "update_api", lambda *a, **kw: None)
    monkeypatch.setattr(plugin, "UserEventsQueueInstance", lambda: SimpleNamespace(has_update_devices=lambda: False))

    def run(lines):
        (tmp_path / "plugins" / f"last_result.{PREFIX}.log").write_text("\n".join("|".join(line) for line in lines) + "\n")
        execute_plugin(SimpleNamespace(sql=None), [], _plugin_dict())
        return calls[-1] if calls else []

    return run


class TestScriptResultRowShapes:
    def test_nine_column_line_has_no_helpers_and_no_scan_values(self, run_script_plugin):
        (event,) = run_script_plugin([_BASE])
        assert len(event) == 19 + SCAN_COUNT
        assert event[15:19] == ("null",) * 4
        assert event[19:] == ("null",) * SCAN_COUNT

    def test_thirteen_column_line_keeps_helpers_and_has_no_scan_values(self, run_script_plugin):
        (event,) = run_script_plugin([_BASE + _HELP])
        assert len(event) == 19 + SCAN_COUNT
        assert event[15:19] == tuple(_HELP)
        assert event[19:] == ("null",) * SCAN_COUNT

    def test_twentyseven_column_line_keeps_helpers_and_scan_values(self, run_script_plugin):
        (event,) = run_script_plugin([_BASE + _HELP + _SCAN])
        assert len(event) == 19 + SCAN_COUNT
        assert event[15:19] == tuple(_HELP)
        assert event[19:] == tuple(_SCAN)

    def test_twentyseven_column_event_is_readable_by_plugin_object_class(self, run_script_plugin):
        (event,) = run_script_plugin([_BASE + _HELP + _SCAN])
        obj = plugin_object_class(_plugin_dict(), event)
        for name, value in zip(SCAN_FIELDS_NAMES, _SCAN):
            assert getattr(obj, name) == value

    def test_mixed_line_lengths_in_one_file_all_import(self, run_script_plugin):
        second = ["aa:bb:cc:dd:ee:02"] + _BASE[1:]
        third = ["aa:bb:cc:dd:ee:03"] + _BASE[1:]
        events = run_script_plugin([_BASE, second + _HELP, third + _HELP + _SCAN])
        assert len(events) == 3
        assert all(len(event) == 19 + SCAN_COUNT for event in events)

    @pytest.mark.parametrize("bad_length", [8, 10, 14, 26, 28])
    def test_line_with_any_other_length_is_skipped(self, run_script_plugin, bad_length):
        line = (_BASE + _HELP + _SCAN + ["x"])[:bad_length]
        assert run_script_plugin([line]) == []
