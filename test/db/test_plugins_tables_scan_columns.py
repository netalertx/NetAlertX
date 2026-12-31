"""
Tests for the eighteen ScanFields columns on Plugins_Objects, Plugins_Events
and Plugins_History.

- The columns are named after the CurrentScan column they feed (scanName, ...).
- They sit after objectGuid, so a freshly created table and an upgraded
  table have the same physical column order.
- An install whose tables predate the columns gets them added on startup.
- Reading rows back through plugin_object_class works on an upgraded table.
"""

import os
import sqlite3
import sys

import pytest

INSTALL_PATH = os.getenv("NETALERTX_APP", "/app")
sys.path.extend([f"{INSTALL_PATH}/server/plugins", f"{INSTALL_PATH}/server"])
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from db.db_upgrade import ensure_CurrentScan, ensure_plugins_tables  # noqa: E402
from db.schema_columns import TABLE_COLUMNS  # noqa: E402
from db_test_helpers import (  # noqa: E402
    APP_SQL_PATH as _APP_SQL_PATH,
    CREATE_PLUGINS_EVENTS,
    CREATE_PLUGINS_HISTORY,
    CREATE_PLUGINS_OBJECTS,
    PluginFakeDB,
    make_plugin_dict,
    make_plugin_event_row,
    no_report_on as _no_report_on,
    plugin_objects_rows,
    seed_plugin_object,
)
from api_server.graphql_types import PluginEntry  # noqa: E402
from plugin import plugin_object_class, process_plugin_events  # noqa: E402
from plugin_helper import (  # noqa: E402
    SCAN_FIELDS_DB_COLUMNS,
    SCAN_FIELDS_NAMES,
    SCAN_FIELDS_TO_CURRENTSCAN_COLUMN,
)

PLUGIN_TABLES = ("Plugins_Objects", "Plugins_Events", "Plugins_History")
PREFIX = "TESTPLG"
NEW_FLAG_COLUMNS = ("scanFavorite", "scanStaticIP", "scanIsNew", "scanIsArchived")

_BASE_COLUMNS_BEFORE_SCAN_FIELDS = (
    '"index" INTEGER, plugin TEXT NOT NULL, objectPrimaryId TEXT NOT NULL, '
    "objectSecondaryId TEXT NOT NULL, dateTimeCreated TEXT NOT NULL, "
    "dateTimeChanged TEXT NOT NULL, watchedValue1 TEXT NOT NULL, "
    "watchedValue2 TEXT NOT NULL, watchedValue3 TEXT NOT NULL, "
    'watchedValue4 TEXT NOT NULL, "status" TEXT NOT NULL, extra TEXT NOT NULL, '
    "userData TEXT NOT NULL, foreignKey TEXT NOT NULL, syncHubNodeName TEXT, "
    "helpVal1 TEXT, helpVal2 TEXT, helpVal3 TEXT, helpVal4 TEXT, objectGuid TEXT, "
    'PRIMARY KEY("index" AUTOINCREMENT)'
)


def _column_names(conn, table):
    """Return the table's column names in physical order."""
    return [row[1] for row in conn.execute(f'PRAGMA table_info("{table}")').fetchall()]


def _create_tables_without_scan_columns(conn):
    """Create the three plugin tables the way an install from before the ScanFields feature has them."""
    for table in PLUGIN_TABLES:
        conn.execute(f"CREATE TABLE {table} ({_BASE_COLUMNS_BEFORE_SCAN_FIELDS})")
    conn.commit()


@pytest.fixture
def fresh_conn():
    """In-memory DB whose plugin tables were created by ensure_plugins_tables()."""
    conn = sqlite3.connect(":memory:")
    assert ensure_plugins_tables(conn.cursor())
    yield conn
    conn.close()


@pytest.fixture
def upgraded_conn():
    """In-memory DB that started without the ScanFields columns and was then upgraded."""
    conn = sqlite3.connect(":memory:")
    _create_tables_without_scan_columns(conn)
    yield conn
    conn.close()


class TestColumnNames:
    def test_columns_are_the_currentscan_targets_in_scanfields_order(self):
        assert SCAN_FIELDS_DB_COLUMNS == tuple(
            SCAN_FIELDS_TO_CURRENTSCAN_COLUMN[name] for name in SCAN_FIELDS_NAMES
        )

    def test_every_column_exists_on_currentscan(self):
        currentscan_ddl = open(_APP_SQL_PATH).read()
        conn = sqlite3.connect(":memory:")
        conn.executescript(currentscan_ddl)
        currentscan_columns = set(_column_names(conn, "CurrentScan"))
        conn.close()
        assert set(SCAN_FIELDS_DB_COLUMNS) <= currentscan_columns

    @pytest.mark.parametrize("table", PLUGIN_TABLES)
    def test_schema_registry_lists_the_same_scan_columns(self, table):
        registered = [c for c in TABLE_COLUMNS[table] if c.startswith("scan")]
        assert registered == list(SCAN_FIELDS_DB_COLUMNS)


class TestNewDeviceFlagColumns:
    """scanFavorite / scanStaticIP / scanIsNew / scanIsArchived: nullable, 0/1-checked, no default."""

    @pytest.fixture
    def currentscan_conn(self):
        """In-memory DB whose CurrentScan was created by ensure_CurrentScan()."""
        conn = sqlite3.connect(":memory:")
        assert ensure_CurrentScan(conn.cursor())
        yield conn
        conn.close()

    def test_new_columns_are_the_last_four_scan_field_columns(self):
        assert SCAN_FIELDS_DB_COLUMNS[-4:] == NEW_FLAG_COLUMNS

    @pytest.mark.parametrize("table", PLUGIN_TABLES)
    def test_plugins_tables_have_the_new_columns(self, fresh_conn, table):
        assert set(NEW_FLAG_COLUMNS) <= set(_column_names(fresh_conn, table))

    def test_app_sql_currentscan_has_the_new_columns(self):
        conn = sqlite3.connect(":memory:")
        conn.executescript(open(_APP_SQL_PATH).read())
        columns = set(_column_names(conn, "CurrentScan"))
        conn.close()
        assert set(NEW_FLAG_COLUMNS) <= columns

    def test_ensure_currentscan_has_the_new_columns(self, currentscan_conn):
        assert set(NEW_FLAG_COLUMNS) <= set(_column_names(currentscan_conn, "CurrentScan"))

    def test_omitted_flags_store_null_not_a_default(self, currentscan_conn):
        currentscan_conn.execute(
            "INSERT INTO CurrentScan (scanMac, scanLastIP) VALUES ('aa:bb:cc:dd:ee:01', '10.0.0.1')"
        )
        row = currentscan_conn.execute(
            "SELECT scanFavorite, scanStaticIP, scanIsNew, scanIsArchived FROM CurrentScan"
        ).fetchone()
        assert row == (None, None, None, None)

    @pytest.mark.parametrize("column", NEW_FLAG_COLUMNS)
    def test_value_other_than_0_or_1_is_rejected(self, currentscan_conn, column):
        cur = currentscan_conn.cursor()
        cur.execute(
            f"INSERT OR IGNORE INTO CurrentScan (scanMac, scanLastIP, {column}) VALUES ('aa:bb:cc:dd:ee:01', '10.0.0.1', 2)"
        )
        assert cur.rowcount == 0

    @pytest.mark.parametrize("column", NEW_FLAG_COLUMNS)
    @pytest.mark.parametrize("value", [0, 1])
    def test_0_and_1_are_accepted(self, currentscan_conn, column, value):
        currentscan_conn.execute(
            f"INSERT INTO CurrentScan (scanMac, scanLastIP, {column}) VALUES ('aa:bb:cc:dd:ee:01', '10.0.0.1', {value})"
        )
        stored = currentscan_conn.execute(f"SELECT {column} FROM CurrentScan").fetchone()[0]
        assert stored == value

    def test_existing_plugins_objects_rows_read_null_after_backfill(self, upgraded_conn):
        seed_plugin_object(upgraded_conn.cursor(), PREFIX, "device_A")
        upgraded_conn.commit()
        assert ensure_plugins_tables(upgraded_conn.cursor())
        columns = ", ".join(NEW_FLAG_COLUMNS)
        rows = upgraded_conn.execute(f"SELECT {columns} FROM Plugins_Objects").fetchall()
        assert rows == [(None, None, None, None)]


class TestColumnOrder:
    @pytest.mark.parametrize("table", PLUGIN_TABLES)
    def test_fresh_table_has_scan_columns_after_objectguid(self, fresh_conn, table):
        columns = _column_names(fresh_conn, table)
        assert columns[-len(SCAN_FIELDS_DB_COLUMNS) - 1] == "objectGuid"
        assert tuple(columns[-len(SCAN_FIELDS_DB_COLUMNS):]) == SCAN_FIELDS_DB_COLUMNS

    @pytest.mark.parametrize("table", PLUGIN_TABLES)
    def test_app_sql_has_scan_columns_after_objectguid(self, table):
        conn = sqlite3.connect(":memory:")
        conn.executescript(open(_APP_SQL_PATH).read())
        columns = _column_names(conn, table)
        conn.close()
        assert columns[-len(SCAN_FIELDS_DB_COLUMNS) - 1] == "objectGuid"
        assert tuple(columns[-len(SCAN_FIELDS_DB_COLUMNS):]) == SCAN_FIELDS_DB_COLUMNS

    @pytest.mark.parametrize(
        "table, ddl",
        [
            ("Plugins_Objects", CREATE_PLUGINS_OBJECTS),
            ("Plugins_Events", CREATE_PLUGINS_EVENTS),
            ("Plugins_History", CREATE_PLUGINS_HISTORY),
        ],
    )
    def test_test_helper_ddl_matches_real_column_order(self, fresh_conn, table, ddl):
        helper_conn = sqlite3.connect(":memory:")
        helper_conn.executescript(ddl)
        assert _column_names(helper_conn, table) == _column_names(fresh_conn, table)
        helper_conn.close()


class TestUpgradeFromTablesWithoutScanColumns:
    @pytest.mark.parametrize("table", PLUGIN_TABLES)
    def test_upgrade_adds_the_columns_in_the_same_order_as_a_fresh_table(
        self, upgraded_conn, fresh_conn, table
    ):
        assert ensure_plugins_tables(upgraded_conn.cursor())
        assert _column_names(upgraded_conn, table) == _column_names(fresh_conn, table)

    def test_upgrade_is_idempotent(self, upgraded_conn):
        assert ensure_plugins_tables(upgraded_conn.cursor())
        before = {t: _column_names(upgraded_conn, t) for t in PLUGIN_TABLES}
        assert ensure_plugins_tables(upgraded_conn.cursor())
        assert {t: _column_names(upgraded_conn, t) for t in PLUGIN_TABLES} == before

    def test_upgrade_keeps_existing_rows(self, upgraded_conn):
        seed_plugin_object(upgraded_conn.cursor(), PREFIX, "device_A")
        upgraded_conn.commit()

        assert ensure_plugins_tables(upgraded_conn.cursor())

        row = upgraded_conn.execute(
            "SELECT objectPrimaryId, scanName FROM Plugins_Objects"
        ).fetchone()
        assert row == ("device_A", None)


class TestApiExposure:
    @pytest.mark.parametrize("table", PLUGIN_TABLES)
    def test_graphql_plugin_entry_accepts_every_column_of_a_row(self, fresh_conn, table):
        """table_plugins_*.json rows carry every column, and PluginEntry(**row) rejects unknown keys."""
        columns = _column_names(fresh_conn, table)
        row = {column: "x" for column in columns}
        row["index"] = 1

        entry = PluginEntry(**row)

        for column in SCAN_FIELDS_DB_COLUMNS:
            assert getattr(entry, column) == "x"


class TestReadingRowsFromAnUpgradedTable:
    def test_scan_values_round_trip_through_the_database(self, upgraded_conn, monkeypatch):
        """An object that existed before the upgrade is read back, then re-persisted with scan values."""
        monkeypatch.setattr("plugin.get_setting_value", _no_report_on)
        seed_plugin_object(upgraded_conn.cursor(), PREFIX, "device_A", watched1="val1")
        upgraded_conn.commit()
        assert ensure_plugins_tables(upgraded_conn.cursor())
        db = PluginFakeDB(upgraded_conn)
        plugin = make_plugin_dict(PREFIX)

        event = make_plugin_event_row(
            PREFIX, "device_A", watched1="val1",
            scan_fields={"name": "kitchen-nas", "presence": "0", "ssid": "iot"},
        )
        process_plugin_events(db, plugin, [event])
        process_plugin_events(db, plugin, [event])

        columns = _column_names(upgraded_conn, "Plugins_Objects")
        rows = plugin_objects_rows(upgraded_conn, PREFIX)
        assert len(rows) == 1
        stored = dict(zip(columns, rows[0]))
        assert stored["scanName"] == "kitchen-nas"
        assert stored["scanPresence"] == "0"
        assert stored["scanSSID"] == "iot"
        assert stored["scanSite"] == "null"
        assert stored["status"] == "watched-not-changed"

    def test_null_scan_values_from_an_upgraded_row_read_as_not_supplied(self):
        """A row written before the columns existed holds SQL NULL, which must read as the "null" sentinel."""
        row = make_plugin_event_row(PREFIX, "device_A", status="watched-not-changed")
        row = row[:19] + (None,) * len(SCAN_FIELDS_NAMES)

        obj = plugin_object_class(make_plugin_dict(PREFIX), row)

        for name in SCAN_FIELDS_NAMES:
            assert getattr(obj, name) == "null"
