"""Regression coverage for discovery freshness from external SQLite queries."""
import sqlite3
import os
import sys
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', '..', 'server'))
import plugin  # noqa: E402


@pytest.fixture
def sqlite_scanner(tmp_path, monkeypatch):
    source = tmp_path / "source.db"
    with sqlite3.connect(source) as conn:
        conn.execute("CREATE TABLE discovered (mac TEXT)")
        conn.execute("INSERT INTO discovered VALUES ('aa:bb:cc:dd:ee:01')")

    connection = sqlite3.connect(":memory:")
    cursor = connection.cursor()
    db = SimpleNamespace(
        sql=cursor,
        get_sql_array=lambda query: [list(row) for row in cursor.execute(query).fetchall()],
    )
    settings = {"DB_PATH": {"value": str(source)}}
    monkeypatch.setattr(plugin, "get_plugin_setting_obj", lambda _plugin, key: settings.get(key))
    monkeypatch.setattr(plugin, "mylog", Mock())
    monkeypatch.setattr(plugin, "handle_empty", lambda value: value)
    mock_state = Mock()
    process_events = Mock()
    monkeypatch.setattr(plugin, "updateState", mock_state)
    monkeypatch.setattr(plugin, "process_plugin_events", process_events)
    monkeypatch.setattr(plugin, "update_api", Mock())
    monkeypatch.setattr(plugin, "UserEventsQueueInstance", lambda: SimpleNamespace(has_update_devices=lambda: False))
    monkeypatch.setattr(plugin, "timeNowUTC", lambda **_: datetime(2026, 1, 1, tzinfo=timezone.utc))

    def run(query, plugin_type="device_scanner"):
        settings["CMD"] = {"value": query}
        plugin.execute_plugin(db, [], {
            "unique_prefix": "TEST",
            "plugin_type": plugin_type,
            "data_source": "sqlite-db-query",
        })
        assert [row[1] for row in connection.execute("PRAGMA database_list")] == ["main"]

    yield run, mock_state, process_events
    connection.close()


QUERY = "SELECT mac, '', '', '', '', '', '', '', '' FROM EXTERNAL_TEST.discovered"


@pytest.mark.parametrize("query, fresh, process", [
    (QUERY, True, True),
    (QUERY + " WHERE 0", True, False),
    ("SELECT mac FROM EXTERNAL_TEST.discovered", False, False),
    ("SELECT * FROM EXTERNAL_TEST.missing", False, False),
])
def test_sqlite_scanner_freshness(sqlite_scanner, query, fresh, process):
    run, state, events = sqlite_scanner
    run(query)
    if fresh:
        state.assert_called_once_with(pluginsStates={
            "TEST": {"lastSuccessTimestamp": 1767225600}
        })
    else:
        state.assert_not_called()
    assert events.called == process


def test_non_scanner_sqlite_query_does_not_record_freshness(sqlite_scanner):
    run, state, events = sqlite_scanner
    run(QUERY, plugin_type="other")
    state.assert_not_called()
    events.assert_called_once()


def test_sqlite_scanner_can_retry_after_failed_query(sqlite_scanner):
    run, state, events = sqlite_scanner
    run("SELECT * FROM EXTERNAL_TEST.missing")
    state.assert_not_called()
    run(QUERY)
    state.assert_called_once()
    events.assert_called_once()
