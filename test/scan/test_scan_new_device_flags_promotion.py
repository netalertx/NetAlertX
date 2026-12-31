"""
Tests for promoting the scanFavorite / scanStaticIP / scanIsNew / scanIsArchived
values into CurrentScan (server/plugin.py:process_plugin_events()).

A plugin that does not supply a flag sends the "null" sentinel (or an empty
string); it must reach CurrentScan as SQL NULL ("use the NEWDEV_* setting").
Each column carries CHECK (col IN (0, 1)) and the promotion INSERT is
"INSERT OR IGNORE", so a literal "null" would silently drop the whole row.
"""

import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from db_test_helpers import (  # noqa: E402
    make_plugin_db,
    make_plugin_dict,
    make_plugin_event_row,
    CREATE_CURRENT_SCAN,
)

from plugin import process_plugin_events  # noqa: E402

PREFIX = "TESTPLG"
MAC = "aa:bb:cc:dd:ee:01"

FLAG_COLUMNS = {
    "favorite": "scanFavorite",
    "staticIP": "scanStaticIP",
    "isNew": "scanIsNew",
    "isArchived": "scanIsArchived",
}


@pytest.fixture
def plugin_db(monkeypatch):
    """PluginFakeDB with a CurrentScan table and plugin settings that declare nothing special."""
    db, conn = make_plugin_db()
    conn.execute(CREATE_CURRENT_SCAN)
    conn.commit()

    def get_setting(key, default=""):
        return [] if key.endswith("_REPORT_ON") else default

    monkeypatch.setattr("plugin.get_setting_value", get_setting)
    yield db, conn
    conn.close()


def _flag_plugin_dict() -> dict:
    """A CurrentScan-mapped plugin that maps scanMac plus the four dedicated flag columns."""
    plugin = make_plugin_dict(PREFIX)
    plugin["mapped_to_table"] = "CurrentScan"
    plugin["database_column_definitions"] = [
        {"column": "objectPrimaryId", "mapped_to_column": "scanMac"},
        {"column": "objectSecondaryId", "mapped_to_column": "scanLastIP"},
    ] + [{"column": column} for column in FLAG_COLUMNS.values()]
    return plugin


def _promote(db, scan_fields):
    """Run one event carrying scan_fields through process_plugin_events()."""
    events = [make_plugin_event_row(PREFIX, MAC, secondary_id="1.2.3.4", scan_fields=scan_fields)]
    process_plugin_events(db, _flag_plugin_dict(), events)


def _flag_row(conn):
    """Return the promoted (scanFavorite, scanStaticIP, scanIsNew, scanIsArchived) tuple."""
    row = conn.execute(
        "SELECT scanFavorite, scanStaticIP, scanIsNew, scanIsArchived FROM CurrentScan WHERE scanMac = ?",
        (MAC,),
    ).fetchone()
    return tuple(row) if row else None


class TestPromotion:
    def test_not_supplied_flags_are_promoted_as_sql_null(self, plugin_db):
        db, conn = plugin_db
        _promote(db, {})
        assert _flag_row(conn) == (None, None, None, None)

    def test_row_is_not_dropped_when_flags_not_supplied(self, plugin_db):
        db, conn = plugin_db
        _promote(db, {})
        assert conn.execute("SELECT COUNT(*) FROM CurrentScan").fetchone()[0] == 1

    @pytest.mark.parametrize("attribute", list(FLAG_COLUMNS))
    def test_empty_string_is_promoted_as_sql_null(self, plugin_db, attribute):
        db, conn = plugin_db
        _promote(db, {attribute: ""})
        assert conn.execute("SELECT COUNT(*) FROM CurrentScan").fetchone()[0] == 1
        assert conn.execute(f"SELECT {FLAG_COLUMNS[attribute]} FROM CurrentScan").fetchone()[0] is None

    def test_supplied_values_are_promoted(self, plugin_db):
        db, conn = plugin_db
        _promote(db, {"favorite": "1", "staticIP": "0", "isNew": "null", "isArchived": "1"})
        assert _flag_row(conn) == (1, 0, None, 1)

    @pytest.mark.parametrize("attribute", list(FLAG_COLUMNS))
    def test_each_flag_lands_in_its_own_column(self, plugin_db, attribute):
        db, conn = plugin_db
        _promote(db, {attribute: "1"})
        expected = tuple(1 if name == attribute else None for name in FLAG_COLUMNS)
        assert _flag_row(conn) == expected

    def test_plugin_without_flag_definitions_leaves_columns_null(self, plugin_db):
        db, conn = plugin_db
        plugin = make_plugin_dict(PREFIX)
        plugin["mapped_to_table"] = "CurrentScan"
        plugin["database_column_definitions"] = [
            {"column": "objectPrimaryId", "mapped_to_column": "scanMac"},
        ]
        process_plugin_events(db, plugin, [make_plugin_event_row(PREFIX, MAC)])
        assert _flag_row(conn) == (None, None, None, None)
