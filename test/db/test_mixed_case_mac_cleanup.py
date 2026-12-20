"""
Regression tests for mixed-case devMac/devParentMAC normalization (issue #1935).

Tests verify that:
- A one-time cleanup lowercases existing mixed-case devMac/devParentMAC
  values, is idempotent, and leaves already-lowercase values untouched.
- trg_lowercase_mac_insert/trg_lowercase_mac_update actually survive
  AppEvent_obj's unconditional trigger wipe (database.py's initDB() call
  order) - the root cause of the reporter's own "triggers logged as
  created, then absent from sqlite_master" observation.
- Once surviving, the triggers still lowercase a future mixed-case write.
"""

import os
import sys
import sqlite3
import tempfile
import shutil
from unittest.mock import patch

import pytest

INSTALL_PATH = os.getenv('NETALERTX_APP', '/app')
sys.path.extend([f"{INSTALL_PATH}/server/plugins", f"{INSTALL_PATH}/server"])
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "server"))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from db.db_upgrade import (  # noqa: E402
    ensure_mac_lowercase_triggers,
    cleanup_existing_mixed_case_macs,
)
from db_test_helpers import make_db, DummyDB  # noqa: E402

_APP_SQL_PATH = os.path.join(
    os.path.dirname(__file__), "..", "..", "server", "db", "schema", "app.sql"
)


@pytest.fixture
def temp_db():
    """Create a temporary database for testing"""
    fd, db_path = tempfile.mkstemp(suffix='.db')
    os.close(fd)

    conn = sqlite3.connect(db_path)
    cursor = conn.cursor()

    cursor.execute("""
        CREATE TABLE Devices (
            devMac TEXT PRIMARY KEY COLLATE NOCASE,
            devParentMAC TEXT,
            devParentMACSource TEXT
        )
    """)

    conn.commit()

    yield cursor, conn

    conn.close()
    os.unlink(db_path)


class TestCleanupExistingMixedCaseMacs:
    """Test suite for the one-time/idempotent devMac/devParentMAC repair migration"""

    def test_cleanup_lowercases_mixed_case_devmac(self, temp_db):
        cursor, conn = temp_db

        cursor.execute(
            "INSERT INTO Devices (devMac, devParentMAC) VALUES (?, ?)",
            ("AA:BB:CC:DD:EE:01", ""),
        )
        conn.commit()

        assert cleanup_existing_mixed_case_macs(cursor) is True

        # Re-select by rowid, not by devMac - a COLLATE NOCASE lookup would
        # "find" the row either way and mask a failure to actually lowercase it.
        cursor.execute("SELECT devMac FROM Devices WHERE rowid = 1")
        assert cursor.fetchone() == ("aa:bb:cc:dd:ee:01",)

    def test_cleanup_lowercases_mixed_case_devparentmac(self, temp_db):
        cursor, conn = temp_db

        cursor.execute(
            "INSERT INTO Devices (devMac, devParentMAC) VALUES (?, ?)",
            ("aa:bb:cc:dd:ee:01", "Internet"),
        )
        conn.commit()

        assert cleanup_existing_mixed_case_macs(cursor) is True

        cursor.execute("SELECT devParentMAC FROM Devices WHERE rowid = 1")
        assert cursor.fetchone() == ("internet",)

    def test_cleanup_is_idempotent(self, temp_db):
        cursor, conn = temp_db

        cursor.execute(
            "INSERT INTO Devices (devMac, devParentMAC) VALUES (?, ?)",
            ("AA:BB:CC:DD:EE:01", "Internet"),
        )
        conn.commit()

        assert cleanup_existing_mixed_case_macs(cursor) is True
        assert cleanup_existing_mixed_case_macs(cursor) is True

        cursor.execute("SELECT devMac, devParentMAC FROM Devices WHERE rowid = 1")
        assert cursor.fetchone() == ("aa:bb:cc:dd:ee:01", "internet")

    def test_cleanup_leaves_already_lowercase_values_untouched(self, temp_db):
        cursor, conn = temp_db

        cursor.execute(
            "INSERT INTO Devices (devMac, devParentMAC) VALUES (?, ?)",
            ("aa:bb:cc:dd:ee:01", "internet"),
        )
        conn.commit()

        cleanup_existing_mixed_case_macs(cursor)

        cursor.execute("SELECT devMac, devParentMAC FROM Devices WHERE rowid = 1")
        assert cursor.fetchone() == ("aa:bb:cc:dd:ee:01", "internet")


class TestTriggerSurvivesAppEventObjWipe:
    """
    Regression test for the actually-reported "triggers disappear" bug:
    AppEvent_obj.drop_all_triggers() (server/workflows/app_events.py) drops
    every trigger in the database with no name filter, and database.py's
    initDB() only explicitly recreates two of the triggers wiped this way -
    not trg_lowercase_mac_insert/trg_lowercase_mac_update.
    """

    def _trigger_names(self, conn):
        rows = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='trigger'"
        ).fetchall()
        return {row[0] for row in rows}

    def test_appevent_obj_wipes_mac_lowercase_triggers(self):
        """Proves the bug: the triggers do not survive AppEvent_obj as called today."""
        from workflows.app_events import AppEvent_obj

        conn = make_db()
        db = DummyDB(conn)

        assert ensure_mac_lowercase_triggers(db.sql) is True
        assert {"trg_lowercase_mac_insert", "trg_lowercase_mac_update"} <= self._trigger_names(conn)

        AppEvent_obj(db)  # unconditionally drops every trigger, recreates only its own

        assert not ({"trg_lowercase_mac_insert", "trg_lowercase_mac_update"} & self._trigger_names(conn)), (
            "trg_lowercase_mac_insert/update unexpectedly survived AppEvent_obj's wipe - "
            "if this now fails, the upstream bug this test guards against may have been "
            "fixed elsewhere; re-check database.py's initDB() call order before deleting this test."
        )

        conn.close()

    def test_recreating_after_appevent_obj_restores_triggers(self):
        """Proves the fix: calling ensure_mac_lowercase_triggers() again after
        AppEvent_obj, matching the new database.py:293-294 line, restores them."""
        from workflows.app_events import AppEvent_obj

        conn = make_db()
        db = DummyDB(conn)

        ensure_mac_lowercase_triggers(db.sql)
        AppEvent_obj(db)
        assert not ({"trg_lowercase_mac_insert", "trg_lowercase_mac_update"} & self._trigger_names(conn))

        assert ensure_mac_lowercase_triggers(db.sql) is True
        assert {"trg_lowercase_mac_insert", "trg_lowercase_mac_update"} <= self._trigger_names(conn)

        conn.close()


class TestInitDBLeavesMacLowercaseTriggersInPlace:
    """
    End-to-end regression guard on database.py's actual initDB() call order -
    not just the two functions called manually in isolation above. If a
    future refactor reorders or drops the ensure_mac_lowercase_triggers()
    recreation call added after AppEvent_obj, this must fail.
    """

    def setup_method(self):
        self._tmpdir = tempfile.mkdtemp()
        self._db_path = os.path.join(self._tmpdir, "test_app.db")

    def teardown_method(self):
        shutil.rmtree(self._tmpdir, ignore_errors=True)

    def test_initdb_leaves_mac_lowercase_triggers_in_place(self):
        from database import DB

        bootstrap = sqlite3.connect(self._db_path)
        with open(_APP_SQL_PATH) as f:
            bootstrap.executescript(f.read())
        bootstrap.close()

        db = DB()
        with patch("database.fullDbPath", self._db_path):
            db.open()
        try:
            db.initDB()

            rows = db.sql_connection.execute(
                "SELECT name FROM sqlite_master WHERE type='trigger'"
            ).fetchall()
            trigger_names = {row[0] for row in rows}
            assert {"trg_lowercase_mac_insert", "trg_lowercase_mac_update"} <= trigger_names, (
                "trg_lowercase_mac_insert/update must still exist after a real "
                "initDB() run - AppEvent_obj's unconditional trigger wipe must not "
                "be the last word on these two triggers."
            )
        finally:
            db.sql_connection.close()


class TestLowercaseTriggersFireOnFutureWrite:
    """Once surviving, the triggers must still do their actual job - no existing
    test exercises the trigger bodies themselves, only their creation."""

    def test_update_trigger_lowercases_mixed_case_devmac(self, temp_db):
        cursor, conn = temp_db

        assert ensure_mac_lowercase_triggers(cursor) is True

        cursor.execute(
            "INSERT INTO Devices (devMac, devParentMAC) VALUES (?, ?)",
            ("aa:bb:cc:dd:ee:01", ""),
        )
        conn.commit()

        # Simulate a future write that bypasses normalize_mac().
        cursor.execute(
            "UPDATE Devices SET devMac = 'AA:BB:CC:DD:EE:01' WHERE rowid = 1"
        )
        conn.commit()

        cursor.execute("SELECT devMac FROM Devices WHERE rowid = 1")
        assert cursor.fetchone() == ("aa:bb:cc:dd:ee:01",)

    def test_update_trigger_lowercases_mixed_case_devparentmac(self, temp_db):
        cursor, conn = temp_db

        assert ensure_mac_lowercase_triggers(cursor) is True

        cursor.execute(
            "INSERT INTO Devices (devMac, devParentMAC) VALUES (?, ?)",
            ("aa:bb:cc:dd:ee:01", "internet"),
        )
        conn.commit()

        cursor.execute(
            "UPDATE Devices SET devParentMAC = 'Internet' WHERE rowid = 1"
        )
        conn.commit()

        cursor.execute("SELECT devParentMAC FROM Devices WHERE rowid = 1")
        assert cursor.fetchone() == ("internet",)
