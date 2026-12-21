"""
Regression test: Plugins_Objects/Plugins_Events/Plugins_History.foreignKey
each have an expression index on LOWER(foreignKey), so getStats()'s
case-insensitive match (plugin_object_instance.py, added after device MAC
normalization could leave Devices.devMac and a historical foreignKey value
in different cases) is an index seek, not a full table scan - the same
pattern already used for Devices.devMac (idx_dev_lower_mac) and
Events.eveMac (idx_eve_lower_mac_date_type).
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "server"))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from db.db_upgrade import ensure_Indexes  # noqa: E402
from db_test_helpers import (  # noqa: E402
    make_db,
    CREATE_PLUGINS_OBJECTS,
    CREATE_PLUGINS_EVENTS,
    CREATE_PLUGINS_HISTORY,
)

_EXPECTED = {
    "Plugins_Objects": "idx_plobj_lower_foreignkey",
    "Plugins_Events": "idx_plev_lower_foreignkey",
    "Plugins_History": "idx_plhist_lower_foreignkey",
}


def _make_db_with_plugin_tables():
    """make_db() (Devices/Events/CurrentScan/Settings/Sessions) plus the
    three Plugins_* tables on the same connection - ensure_Indexes() touches
    both Events (its dedupe cleanup) and the Plugins_* tables, so a bare
    make_plugin_db() alone is missing Events."""
    conn = make_db()
    conn.executescript(CREATE_PLUGINS_OBJECTS + CREATE_PLUGINS_EVENTS + CREATE_PLUGINS_HISTORY)
    conn.commit()
    return conn


def _index_names(conn):
    rows = conn.execute("SELECT name FROM sqlite_master WHERE type='index'").fetchall()
    return {row[0] for row in rows}


def _query_plan(conn, table):
    rows = conn.execute(
        f"EXPLAIN QUERY PLAN SELECT * FROM {table} WHERE LOWER(foreignKey) = LOWER(?)",
        ("aa:bb:cc:dd:ee:01",),
    ).fetchall()
    return " ".join(str(row[-1]) for row in rows)


def test_lower_foreignkey_indexes_exist_after_ensure_indexes():
    """ensure_Indexes() creates a LOWER(foreignKey) expression index on all
    three Plugins_* tables."""
    conn = _make_db_with_plugin_tables()
    ensure_Indexes(conn)

    names = _index_names(conn)
    for index_name in _EXPECTED.values():
        assert index_name in names, f"{index_name} missing after ensure_Indexes()"


def test_getstats_style_query_uses_the_index_not_a_full_scan():
    """The exact query shape getStats() runs (LOWER(foreignKey) = LOWER(?))
    is served by the new index, not a full table SCAN, for each table."""
    conn = _make_db_with_plugin_tables()
    ensure_Indexes(conn)

    for table, index_name in _EXPECTED.items():
        plan = _query_plan(conn, table)
        assert "SCAN" not in plan, f"{table}: expected an index search, got a full scan: {plan}"
        assert index_name in plan, f"{table}: expected plan to use {index_name}, got: {plan}"
