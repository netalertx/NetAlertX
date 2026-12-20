"""
Regression tests for mixed-case devMac/devParentMAC normalization (issue #1935).

Tests verify that:
- A one-time cleanup lowercases existing mixed-case devMac/devParentMAC
  values, is idempotent, and leaves already-lowercase values untouched.
- trg_lowercase_mac_insert/trg_lowercase_mac_update survive AppEvent_obj's
  unconditional trigger wipe (database.py's initDB() call order).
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

from database import DB  # noqa: E402
from db.db_upgrade import (  # noqa: E402
    ensure_mac_lowercase_triggers,
    cleanup_existing_mixed_case_macs,
)
from db_test_helpers import make_db, make_device_dict, insert_device_from_dict, DummyDB  # noqa: E402
from workflows.app_events import AppEvent_obj  # noqa: E402

_APP_SQL_PATH = os.path.join(
    os.path.dirname(__file__), "..", "..", "server", "db", "schema", "app.sql"
)


@pytest.fixture
def temp_db():
    """In-memory Devices database (via the shared make_db() factory), as a
    (cursor, connection) pair for tests that run raw SQL directly."""
    conn = make_db()
    yield conn.cursor(), conn
    conn.close()


def _row_by_rowid(cursor, *columns):
    """Fetch the given columns for the row at rowid 1, as a plain tuple -
    avoids a devMac lookup, which would match case-insensitively (COLLATE
    NOCASE) and mask a failure to actually lowercase it. make_db()'s
    connection sets row_factory to sqlite3.Row, which isn't tuple-equal by
    default, so the result is converted explicitly."""
    cursor.execute(f"SELECT {', '.join(columns)} FROM Devices WHERE rowid = 1")
    return tuple(cursor.fetchone())


class TestCleanupExistingMixedCaseMacs:
    """Test suite for the one-time/idempotent devMac/devParentMAC repair migration"""

    def test_cleanup_lowercases_mixed_case_devmac(self, temp_db):
        """A mixed-case devMac is rewritten to lowercase."""
        cursor, conn = temp_db
        mixed_case_mac = "aa:bb:cc:dd:ee:01".upper()

        insert_device_from_dict(conn, make_device_dict(mac=mixed_case_mac))

        assert cleanup_existing_mixed_case_macs(cursor) is True
        assert _row_by_rowid(cursor, "devMac") == ("aa:bb:cc:dd:ee:01",)

    def test_cleanup_lowercases_mixed_case_devparentmac(self, temp_db):
        """A mixed-case devParentMAC is rewritten to lowercase."""
        cursor, conn = temp_db
        mixed_case_parent = "internet".upper()

        insert_device_from_dict(conn, make_device_dict(mac="aa:bb:cc:dd:ee:01", devParentMAC=mixed_case_parent))

        assert cleanup_existing_mixed_case_macs(cursor) is True
        assert _row_by_rowid(cursor, "devParentMAC") == ("internet",)

    def test_cleanup_is_idempotent(self, temp_db):
        """Running the cleanup twice leaves the same, fully-lowercased result."""
        cursor, conn = temp_db
        mixed_case_mac = "aa:bb:cc:dd:ee:01".upper()
        mixed_case_parent = "internet".upper()

        insert_device_from_dict(conn, make_device_dict(mac=mixed_case_mac, devParentMAC=mixed_case_parent))

        assert cleanup_existing_mixed_case_macs(cursor) is True
        assert cleanup_existing_mixed_case_macs(cursor) is True
        assert _row_by_rowid(cursor, "devMac", "devParentMAC") == ("aa:bb:cc:dd:ee:01", "internet")

    def test_cleanup_leaves_already_lowercase_values_untouched(self, temp_db):
        """Already-lowercase values are not modified by the cleanup."""
        cursor, conn = temp_db

        insert_device_from_dict(conn, make_device_dict(mac="aa:bb:cc:dd:ee:01", devParentMAC="internet"))

        cleanup_existing_mixed_case_macs(cursor)
        assert _row_by_rowid(cursor, "devMac", "devParentMAC") == ("aa:bb:cc:dd:ee:01", "internet")


class TestTriggerSurvivesAppEventObjWipe:
    """
    Regression tests for the actually-reported "triggers disappear" bug:
    AppEvent_obj.drop_all_triggers() (server/workflows/app_events.py) drops
    every trigger in the database with no name filter, and database.py's
    initDB() only explicitly recreates two of the triggers wiped this way -
    not trg_lowercase_mac_insert/trg_lowercase_mac_update.
    """

    def _trigger_names(self, conn):
        """Return the set of trigger names currently defined on the database."""
        rows = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='trigger'"
        ).fetchall()
        return {row[0] for row in rows}

    def test_appevent_obj_wipes_mac_lowercase_triggers(self):
        """AppEvent_obj's trigger wipe removes trg_lowercase_mac_insert/update
        and does not recreate them."""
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
        """Calling ensure_mac_lowercase_triggers() again after AppEvent_obj
        (matching database.py's post-wipe recreation block) restores both
        triggers."""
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
        """Create a temporary directory to hold this test's SQLite file."""
        self._tmpdir = tempfile.mkdtemp()
        self._db_path = os.path.join(self._tmpdir, "test_app.db")

    def teardown_method(self):
        """Remove the temporary directory created in setup_method()."""
        shutil.rmtree(self._tmpdir, ignore_errors=True)

    def test_initdb_leaves_mac_lowercase_triggers_in_place(self):
        """A real initDB() run against an app.sql-bootstrapped database
        leaves both MAC-lowercasing triggers installed."""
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
    """Once surviving, the triggers must still do their actual job - no other
    test exercises the trigger bodies themselves, only their creation."""

    def test_update_trigger_lowercases_mixed_case_devmac(self, temp_db):
        """An UPDATE that writes a mixed-case devMac is lowercased by the
        trigger, simulating a future write that bypasses normalize_mac()."""
        cursor, conn = temp_db
        mixed_case_mac = "aa:bb:cc:dd:ee:01".upper()

        assert ensure_mac_lowercase_triggers(cursor) is True
        insert_device_from_dict(conn, make_device_dict(mac="aa:bb:cc:dd:ee:01"))

        cursor.execute("UPDATE Devices SET devMac = ? WHERE rowid = 1", (mixed_case_mac,))
        conn.commit()

        assert _row_by_rowid(cursor, "devMac") == ("aa:bb:cc:dd:ee:01",)

    def test_update_trigger_lowercases_mixed_case_devparentmac(self, temp_db):
        """An UPDATE that writes a mixed-case devParentMAC is lowercased by
        the trigger, simulating a future write that bypasses normalize_mac()."""
        cursor, conn = temp_db
        mixed_case_parent = "internet".upper()

        assert ensure_mac_lowercase_triggers(cursor) is True
        insert_device_from_dict(conn, make_device_dict(mac="aa:bb:cc:dd:ee:01", devParentMAC="internet"))

        cursor.execute("UPDATE Devices SET devParentMAC = ? WHERE rowid = 1", (mixed_case_parent,))
        conn.commit()

        assert _row_by_rowid(cursor, "devParentMAC") == ("internet",)
