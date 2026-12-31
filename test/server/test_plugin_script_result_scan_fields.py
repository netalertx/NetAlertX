"""
Tests for the rows execute_plugin() builds from a "script" plugin's result file.

A line has 9, 13, 27 or 31 columns (27 = the 13 plus the fourteen original
ScanFields values, 31 = the 13 plus all eighteen, in SCAN_FIELDS_NAMES order).
Whatever the length, the event tuple handed on to process_plugin_events() must
be one plugin_object_class can read: 19 base values, then the 18 scan values -
and one 27- or 31-column line must not cost the other lines of the same file
their import.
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
from plugin_helper import Plugin_Object, ScanFields, SCAN_FIELDS_NAMES  # noqa: E402
from db_test_helpers import (  # noqa: E402
    PLUGIN_RESULT_BASE_ROW as _BASE,
    PLUGIN_RESULT_HELP_VALUES as _HELP,
    PLUGIN_RESULT_SCAN_VALUES as _SCAN,
)

PREFIX = "TESTSCR"
SCAN_COUNT = len(SCAN_FIELDS_NAMES)

ORIGINAL_SCAN_COUNT = 14
NEW_FLAG_NAMES = ("favorite", "staticIP", "isNew", "isArchived")
ORIGINAL_SCAN_VALUES = [f"scan-{name}" for name in SCAN_FIELDS_NAMES[:ORIGINAL_SCAN_COUNT]]
NEW_FLAG_VALUES = ["1", "0", "null", "1"]
FULL_SCAN_VALUES = ORIGINAL_SCAN_VALUES + NEW_FLAG_VALUES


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
        """A 9-column line is padded so helpers and every scan value read "null"."""
        (event,) = run_script_plugin([_BASE])
        assert len(event) == 19 + SCAN_COUNT
        assert event[15:19] == ("null",) * 4
        assert event[19:] == ("null",) * SCAN_COUNT

    def test_thirteen_column_line_keeps_helpers_and_has_no_scan_values(self, run_script_plugin):
        """A 13-column line keeps its helpVal values and pads every scan value with "null"."""
        (event,) = run_script_plugin([_BASE + _HELP])
        assert len(event) == 19 + SCAN_COUNT
        assert event[15:19] == tuple(_HELP)
        assert event[19:] == ("null",) * SCAN_COUNT

    def test_full_scan_line_keeps_helpers_and_scan_values(self, run_script_plugin):
        """A line carrying the first 14 scan values keeps them and pads the remaining flags with "null"."""
        (event,) = run_script_plugin([_BASE + _HELP + _SCAN])
        assert len(event) == 19 + SCAN_COUNT
        assert event[15:19] == tuple(_HELP)
        assert event[19:] == tuple(_SCAN)

    def test_full_scan_event_is_readable_by_plugin_object_class(self, run_script_plugin):
        """The imported event maps onto plugin_object_class attributes in SCAN_FIELDS_NAMES order."""
        (event,) = run_script_plugin([_BASE + _HELP + _SCAN])
        obj = plugin_object_class(_plugin_dict(), event)
        for name, value in zip(SCAN_FIELDS_NAMES, _SCAN):
            assert getattr(obj, name) == value

    def test_mixed_line_lengths_in_one_file_all_import(self, run_script_plugin):
        """Lines of different valid lengths in one result file all import at the full width."""
        second = ["aa:bb:cc:dd:ee:02"] + _BASE[1:]
        third = ["aa:bb:cc:dd:ee:03"] + _BASE[1:]
        events = run_script_plugin([_BASE, second + _HELP, third + _HELP + _SCAN])
        assert len(events) == 3
        assert all(len(event) == 19 + SCAN_COUNT for event in events)

    @pytest.mark.parametrize("bad_length", [8, 10, 14, 26, 28, 29, 30, 32])
    def test_line_with_any_other_length_is_skipped(self, run_script_plugin, bad_length):
        """A line whose column count is not 9, 13, 27 or 31 is dropped."""
        line = (_BASE + _HELP + FULL_SCAN_VALUES + ["x"])[:bad_length]
        assert run_script_plugin([line]) == []


class TestNewDeviceFlagColumns:
    """favorite / staticIP / isNew / isArchived are the last four ScanFields values (columns 28-31)."""

    def test_new_names_are_appended_after_the_original_fourteen(self):
        """The four flag names come after syncHubNode in SCAN_FIELDS_NAMES."""
        assert SCAN_FIELDS_NAMES[ORIGINAL_SCAN_COUNT - 1] == "syncHubNode"
        assert SCAN_FIELDS_NAMES[ORIGINAL_SCAN_COUNT:] == NEW_FLAG_NAMES

    def test_thirtyone_column_line_keeps_every_scan_value(self, run_script_plugin):
        """A 31-column line keeps helpers and all 18 scan values."""
        (event,) = run_script_plugin([_BASE + _HELP + FULL_SCAN_VALUES])
        assert len(event) == 19 + 18
        assert event[15:19] == tuple(_HELP)
        assert event[19:] == tuple(FULL_SCAN_VALUES)

    def test_thirtyone_column_event_is_readable_by_plugin_object_class(self, run_script_plugin):
        """The four flag values are readable as plugin_object_class attributes."""
        (event,) = run_script_plugin([_BASE + _HELP + FULL_SCAN_VALUES])
        obj = plugin_object_class(_plugin_dict(), event)
        assert [getattr(obj, name) for name in NEW_FLAG_NAMES] == NEW_FLAG_VALUES

    def test_twentyseven_column_line_still_accepted_and_pads_four_nulls(self, run_script_plugin):
        """A 27-column line is still accepted and the four flags read "null"."""
        (event,) = run_script_plugin([_BASE + _HELP + ORIGINAL_SCAN_VALUES])
        assert len(event) == 19 + 18
        assert event[19:19 + ORIGINAL_SCAN_COUNT] == tuple(ORIGINAL_SCAN_VALUES)
        assert event[19 + ORIGINAL_SCAN_COUNT:] == ("null",) * 4

    def test_mixed_9_13_27_31_lines_in_one_file_all_import(self, run_script_plugin):
        """Lines of all four valid lengths in one result file import together at the full width."""
        macs = [f"aa:bb:cc:dd:ee:{n:02x}" for n in range(4)]
        lines = [
            [macs[0]] + _BASE[1:],
            [macs[1]] + _BASE[1:] + _HELP,
            [macs[2]] + _BASE[1:] + _HELP + ORIGINAL_SCAN_VALUES,
            [macs[3]] + _BASE[1:] + _HELP + FULL_SCAN_VALUES,
        ]
        events = run_script_plugin(lines)
        assert len(events) == 4
        assert all(len(event) == 19 + 18 for event in events)


class TestScanFieldsWrite:
    """Plugin_Object.write() emits a 31-column line; the four new flags serialize as 1/0/null."""

    def _written_columns(self, scan_fields):
        """Return the pipe-split columns Plugin_Object.write() produces for the given ScanFields."""
        return Plugin_Object(primaryId="aa:bb:cc:dd:ee:01", scan_fields=scan_fields).write().rstrip("\n").split("|")

    def test_write_emits_thirtyone_columns(self):
        """Passing any ScanFields makes write() emit 31 columns."""
        assert len(self._written_columns(ScanFields())) == 31

    def test_booleans_serialize_as_1_0_and_unset_as_null(self):
        """True/False serialize as "1"/"0" and an unset flag as "null"."""
        columns = self._written_columns(ScanFields(favorite=True, staticIP=False))
        assert columns[-4:] == ["1", "0", "null", "null"]

    def test_all_four_flags_never_serialize_as_python_bool_text(self):
        """No flag is ever written as the text "True" or "False"."""
        columns = self._written_columns(ScanFields(favorite=True, staticIP=False, isNew=True, isArchived=False))
        assert columns[-4:] == ["1", "0", "1", "0"]
        assert "True" not in columns and "False" not in columns

    def test_new_flags_do_not_shift_the_original_fourteen(self):
        """Setting a flag leaves the original 14 scan columns in place."""
        columns = self._written_columns(ScanFields(presence=True, syncHubNode="node-1", favorite=True))
        assert columns[13] == "1"
        assert columns[13 + ORIGINAL_SCAN_COUNT - 1] == "node-1"
        assert columns[13 + ORIGINAL_SCAN_COUNT] == "1"
