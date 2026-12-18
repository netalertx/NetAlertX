"""
The Plugins_Objects / Plugins_Events / Plugins_History DDL is rendered from one
column spec (server/db/schema_columns.py). These tests pin the rendered SQL to
the committed server/db/schema/app.sql text, and check the runtime creator
(db_upgrade.ensure_plugins_tables()) builds the same tables.
"""

import os
import re
import sqlite3
import sys

import pytest

INSTALL_PATH = os.getenv("NETALERTX_APP", "/app")
sys.path.extend([f"{INSTALL_PATH}/server/plugins", f"{INSTALL_PATH}/server"])
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "server"))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from plugin_helper import SCAN_FIELDS_DB_COLUMNS  # noqa: E402
from db.schema_columns import (  # noqa: E402
    PLUGINS_COLUMNS,
    PLUGINS_COLUMN_SPEC,
    PLUGINS_TABLES,
    plugins_table_sql,
)
from db.db_upgrade import ensure_plugins_tables  # noqa: E402
from db.sync_plugins_tables_sql import BEGIN_MARKER, END_MARKER, sync_app_sql  # noqa: E402

_APP_SQL_PATH = os.path.join(
    os.path.dirname(__file__), "..", "..", "server", "db", "schema", "app.sql"
)


def _normalize(sql):
    """Collapse whitespace so layout differences don't count as drift."""
    sql = re.sub(r"\s+", " ", sql).strip()
    return re.sub(r"\s*([(),;])\s*", r"\1", sql)


def _app_sql_statement(table):
    """Return the CREATE TABLE statement for table as written in app.sql."""
    with open(_APP_SQL_PATH) as handle:
        app_sql = handle.read()
    match = re.search(rf"CREATE TABLE {table}\(.*?\n\s*\);", app_sql, re.S)
    assert match, f"{table} not found in app.sql"
    return match.group(0)


def _table_info(conn, table):
    """Return SQLite's own view of a table: (name, type, notnull, default, pk)."""
    return [
        (row[1], row[2], row[3], row[4], row[5])
        for row in conn.execute(f'PRAGMA table_info("{table}")').fetchall()
    ]


class TestRenderedSqlMatchesAppSql:
    @pytest.mark.parametrize("table", PLUGINS_TABLES)
    def test_rendered_ddl_equals_app_sql(self, table):
        rendered = plugins_table_sql(table, if_not_exists=False)
        assert _normalize(rendered) == _normalize(_app_sql_statement(table))

    @pytest.mark.parametrize("table", PLUGINS_TABLES)
    def test_if_not_exists_variant(self, table):
        rendered = plugins_table_sql(table, if_not_exists=True)
        assert rendered.lstrip().startswith(f"CREATE TABLE IF NOT EXISTS {table}(")

    def test_unknown_table_is_rejected(self):
        with pytest.raises(ValueError):
            plugins_table_sql("Devices")


class TestSpecAndColumnsAgree:
    def test_columns_dict_is_derived_from_spec(self):
        assert list(PLUGINS_COLUMNS.items()) == [(n, t) for n, t, _ in PLUGINS_COLUMN_SPEC]

    def test_scan_columns_follow_object_guid(self):
        names = list(PLUGINS_COLUMNS)
        start = names.index("objectGuid") + 1
        assert tuple(names[start:]) == tuple(SCAN_FIELDS_DB_COLUMNS)


class TestEnsurePluginsTablesBuildsSameTables:
    def test_runtime_tables_match_app_sql(self):
        runtime = sqlite3.connect(":memory:")
        assert ensure_plugins_tables(runtime.cursor())

        bootstrap = sqlite3.connect(":memory:")
        with open(_APP_SQL_PATH) as handle:
            bootstrap.executescript(handle.read())

        for table in PLUGINS_TABLES:
            assert _table_info(runtime, table) == _table_info(bootstrap, table), table

        autoincrement = runtime.execute(
            "SELECT sql FROM sqlite_master WHERE name = 'Plugins_Objects'"
        ).fetchone()[0]
        assert "AUTOINCREMENT" in autoincrement.upper()


class TestAppSqlGeneratedBlock:
    def test_committed_app_sql_is_in_sync(self, tmp_path):
        copy = tmp_path / "app.sql"
        with open(_APP_SQL_PATH) as handle:
            copy.write_text(handle.read())
        assert sync_app_sql(str(copy)) is False, (
            "app.sql's generated Plugins_* block is stale - run "
            "python3 server/db/sync_plugins_tables_sql.py"
        )

    def test_stale_block_is_rewritten_and_idempotent(self, tmp_path):
        with open(_APP_SQL_PATH) as handle:
            original = handle.read()
        stale = original.replace("scanSyncHubNode TEXT", "scanSyncHubNodeX TEXT", 1)
        assert stale != original
        path = tmp_path / "app.sql"
        path.write_text(stale)

        assert sync_app_sql(str(path)) is True
        assert path.read_text() == original
        assert sync_app_sql(str(path)) is False

    def test_text_outside_block_is_untouched(self, tmp_path):
        with open(_APP_SQL_PATH) as handle:
            original = handle.read()
        before = original[: original.index(BEGIN_MARKER)]
        after = original[original.index(END_MARKER) + len(END_MARKER):]
        path = tmp_path / "app.sql"
        path.write_text(original.replace("scanSite TEXT", "scanSiteX TEXT", 1))

        sync_app_sql(str(path))
        rewritten = path.read_text()
        assert rewritten.startswith(before)
        assert rewritten.endswith(after)

    def test_missing_markers_raise(self, tmp_path):
        path = tmp_path / "app.sql"
        path.write_text("CREATE TABLE X(a TEXT);\n")
        with pytest.raises(ValueError):
            sync_app_sql(str(path))
