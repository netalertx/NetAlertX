"""
Tests for the rows execute_plugin() builds from the "app-db-query" and
"sqlite-db-query" data sources.

A query row has 9, 13, 27 or 31 columns (27 = the 13 plus the fourteen original
ScanFields values, 31 = the 13 plus all eighteen, in SCAN_FIELDS_NAMES order),
the same shapes a script plugin may print. Whatever the length, the event tuple
handed on to process_plugin_events() must be one plugin_object_class can read:
19 base values, then the 18 scan values.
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
    PLUGIN_RESULT_BASE_ROW as _BASE_ROW,
    PLUGIN_RESULT_HELP_VALUES as _HELP_VALUES,
    PLUGIN_RESULT_SCAN_VALUES as _SCAN_VALUES,
)

PREFIX = "TESTQRY"
SCAN_COUNT = len(SCAN_FIELDS_NAMES)

ORIGINAL_SCAN_COUNT = 14
ORIGINAL_SCAN_VALUES = [f"scan-{name}" for name in SCAN_FIELDS_NAMES[:ORIGINAL_SCAN_COUNT]]
NEW_FLAG_VALUES = ["1", "0", "null", "1"]
FULL_SCAN_VALUES = ORIGINAL_SCAN_VALUES + NEW_FLAG_VALUES


class _FakeSql:
    """Minimal cursor stand-in: swallows ATTACH/DETACH for sqlite-db-query."""

    def execute(self, *_args, **_kwargs):
        return self


class _FakeDB:
    """Minimal db stand-in returning a canned query result."""

    def __init__(self, rows):
        self.sql = _FakeSql()
        self._rows = rows

    def get_sql_array(self, _query):
        return self._rows


def _plugin_dict(data_source):
    settings = [
        {"function": "CMD", "value": "SELECT 1"},
        {"function": "WATCH", "value": ["watchedValue1"]},
    ]
    if data_source == "sqlite-db-query":
        settings.append({"function": "DB_PATH", "value": "/tmp/external.db"})
    return {"unique_prefix": PREFIX, "data_source": data_source, "settings": settings}


@pytest.fixture
def captured(monkeypatch):
    """Run execute_plugin() and return the event tuples it passed on."""
    calls = []

    monkeypatch.setattr(plugin, "process_plugin_events", lambda db, plg, params, **kw: calls.append(list(params)))
    monkeypatch.setattr(plugin, "update_api", lambda *a, **kw: None)
    monkeypatch.setattr(plugin, "UserEventsQueueInstance", lambda: SimpleNamespace(has_update_devices=lambda: False))

    def run(data_source, rows):
        execute_plugin(_FakeDB(rows), [], _plugin_dict(data_source))
        return calls[-1] if calls else []

    return run


DATA_SOURCES = ["app-db-query", "sqlite-db-query"]


@pytest.mark.parametrize("data_source", DATA_SOURCES)
class TestQueryRowShapes:
    def test_nine_column_row_carries_no_helpers_and_no_scan_values(self, captured, data_source):
        """A 9-column row is padded so helpers and every scan value read "null"."""
        (event,) = captured(data_source, [list(_BASE_ROW)])
        assert len(event) == 19 + SCAN_COUNT
        assert event[15:19] == ("null",) * 4
        assert event[19:] == ("null",) * SCAN_COUNT

    def test_thirteen_column_row_keeps_helpers_and_has_no_scan_values(self, captured, data_source):
        """A 13-column row keeps its helpVal values and pads every scan value with "null"."""
        (event,) = captured(data_source, [_BASE_ROW + _HELP_VALUES])
        assert len(event) == 19 + SCAN_COUNT
        assert event[15:19] == tuple(_HELP_VALUES)
        assert event[19:] == ("null",) * SCAN_COUNT

    def test_full_scan_row_keeps_helpers_and_scan_values(self, captured, data_source):
        """A row carrying the first 14 scan values keeps them and pads the remaining flags with "null"."""
        (event,) = captured(data_source, [_BASE_ROW + _HELP_VALUES + _SCAN_VALUES])
        assert len(event) == 19 + SCAN_COUNT
        assert event[15:19] == tuple(_HELP_VALUES)
        assert event[19:] == tuple(_SCAN_VALUES)

    def test_event_is_readable_by_plugin_object_class(self, captured, data_source):
        """The captured event maps onto plugin_object_class attributes in SCAN_FIELDS_NAMES order."""
        (event,) = captured(data_source, [_BASE_ROW + _HELP_VALUES + _SCAN_VALUES])
        obj = plugin_object_class(_plugin_dict(data_source), event)
        for name, value in zip(SCAN_FIELDS_NAMES, _SCAN_VALUES):
            assert getattr(obj, name) == value

    def test_thirtyone_column_row_accepted_with_new_flag_values(self, captured, data_source):
        """A 31-column row is accepted and all 18 scan values, flags included, are kept."""
        (event,) = captured(data_source, [_BASE_ROW + _HELP_VALUES + FULL_SCAN_VALUES])
        assert len(event) == 19 + 18
        assert event[19:] == tuple(FULL_SCAN_VALUES)

    def test_twentyseven_column_row_still_accepted_and_pads_four_nulls(self, captured, data_source):
        """A 27-column row is still accepted and the four creation-time flags read "null"."""
        (event,) = captured(data_source, [_BASE_ROW + _HELP_VALUES + ORIGINAL_SCAN_VALUES])
        assert len(event) == 19 + 18
        assert event[19:19 + ORIGINAL_SCAN_COUNT] == tuple(ORIGINAL_SCAN_VALUES)
        assert event[19 + ORIGINAL_SCAN_COUNT:] == ("null",) * 4

    @pytest.mark.parametrize("bad_length", [8, 10, 12, 14, 26, 28, 29, 30, 32])
    def test_row_with_any_other_length_is_skipped(self, captured, data_source, bad_length):
        """A row whose column count is not 9, 13, 27 or 31 is dropped."""
        row = (_BASE_ROW + _HELP_VALUES + FULL_SCAN_VALUES + ["x"])[:bad_length]
        assert captured(data_source, [row]) == []

    @pytest.mark.parametrize("primary_id", ["", "null"])
    def test_row_without_primary_id_is_skipped(self, captured, data_source, primary_id):
        """A row with an empty or "null" primaryId is dropped."""
        row = [primary_id] + _BASE_ROW[1:]
        assert captured(data_source, [row]) == []
