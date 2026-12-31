"""
Tests for the scanFavorite / scanStaticIP / scanIsNew / scanIsArchived columns
(server/scan/device_handling.py:create_new_devices()).

Each column is nullable: NULL means "plugin did not say, use the NEWDEV_*
setting". A non-NULL value overrides that setting for a device being created.
The flags are creation-time-only: an already-existing device is never touched,
and the "New Device" event is written regardless of devIsNew/devIsArchived.
Several plugins reporting the same new MAC resolve with MAX() over the
rows with scanCreatesDevice = 1: any 1 wins, NULL is ignored, all-NULL falls back to the setting.
"""

import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from db_test_helpers import (  # noqa: E402
    make_db,
    make_current_scan_dict,
    insert_current_scan_row_from_dict,
    insert_device,
    DummyDB,
)

from server.scan import device_handling  # noqa: E402

MAC = "aa:bb:cc:dd:ee:01"
OTHER_MAC = "aa:bb:cc:dd:ee:02"

SETTINGS = {
    "NEWDEV_devAlertEvents": 1,
    "NEWDEV_devAlertDown": 1,
    "NEWDEV_devPresentLastScan": 0,
    "NEWDEV_devIsArchived": 0,
    "NEWDEV_devIsNew": 0,
    "NEWDEV_devSkipRepeated": 0,
    "NEWDEV_devScan": 0,
    "NEWDEV_devFavorite": 0,
    "NEWDEV_devStaticIP": 0,
    "NEWDEV_devLogEvents": 0,
    "NEWDEV_devReqNicsOnline": 0,
}


@pytest.fixture(autouse=True)
def _settings(monkeypatch):
    """Serve NEWDEV_* values from SETTINGS; a test overrides one with monkeypatch.setitem."""
    snapshot = dict(SETTINGS)

    def fake_get_setting_value(key, default=""):
        return snapshot.get(key, default)

    monkeypatch.setattr("helper.get_setting_value", fake_get_setting_value)
    monkeypatch.setattr("server.scan.device_handling.get_setting_value", fake_get_setting_value)
    return snapshot


@pytest.fixture
def newdev(_settings):
    """Return the live NEWDEV_* dict so a test can change a default before creating devices."""
    return _settings


def _flags(conn, mac):
    """Return (devFavorite, devStaticIP, devIsNew, devIsArchived) for one device."""
    row = conn.execute(
        "SELECT devFavorite, devStaticIP, devIsNew, devIsArchived FROM Devices WHERE devMac = ?",
        (mac,),
    ).fetchone()
    return tuple(row) if row else None


def _create(rows, mac=MAC):
    """Insert CurrentScan rows, run create_new_devices(), return (conn, flags-of-mac)."""
    conn = make_db()
    for row in rows:
        insert_current_scan_row_from_dict(conn, row)
    device_handling.create_new_devices(DummyDB(conn))
    return conn, _flags(conn, mac)


class TestStaticIP:
    def test_static_ip_one_creates_a_static_device(self):
        _, flags = _create([make_current_scan_dict(MAC, scanStaticIP=1)])
        assert flags[1] == 1

    def test_static_ip_unset_uses_newdev_default_zero(self):
        """An omitted staticIP with NEWDEV_devStaticIP=0 creates a non-static device."""
        _, flags = _create([make_current_scan_dict(MAC)])
        assert flags[1] == 0

    def test_static_ip_unset_uses_newdev_setting_one(self, newdev):
        """An omitted staticIP follows NEWDEV_devStaticIP=1."""
        newdev["NEWDEV_devStaticIP"] = 1
        _, flags = _create([make_current_scan_dict(MAC)])
        assert flags[1] == 1

    def test_static_ip_zero_overrides_newdev_setting_one(self, newdev):
        """An explicit staticIP=0 beats NEWDEV_devStaticIP=1."""
        newdev["NEWDEV_devStaticIP"] = 1
        _, flags = _create([make_current_scan_dict(MAC, scanStaticIP=0)])
        assert flags[1] == 0

    def test_static_ip_zero_stays_zero(self):
        _, flags = _create([make_current_scan_dict(MAC, scanStaticIP=0)])
        assert flags[1] == 0


class TestFlagsOverrideNewDevSettings:
    def test_favorite_one_overrides_default_zero(self):
        _, flags = _create([make_current_scan_dict(MAC, scanFavorite=1)])
        assert flags[0] == 1

    def test_archived_one_overrides_default_zero(self):
        _, flags = _create([make_current_scan_dict(MAC, scanIsArchived=1)])
        assert flags[3] == 1

    def test_is_new_zero_overrides_setting_one(self, newdev):
        newdev["NEWDEV_devIsNew"] = 1
        _, flags = _create([make_current_scan_dict(MAC, scanIsNew=0)])
        assert flags[2] == 0

    def test_favorite_zero_overrides_setting_one(self, newdev):
        newdev["NEWDEV_devFavorite"] = 1
        _, flags = _create([make_current_scan_dict(MAC, scanFavorite=0)])
        assert flags[0] == 0

    def test_unset_flags_keep_the_newdev_defaults(self, newdev):
        newdev["NEWDEV_devFavorite"] = 1
        newdev["NEWDEV_devStaticIP"] = 1
        newdev["NEWDEV_devIsNew"] = 1
        newdev["NEWDEV_devIsArchived"] = 1
        _, flags = _create([make_current_scan_dict(MAC)])
        assert flags == (1, 1, 1, 1)

    def test_each_flag_is_independent(self, newdev):
        newdev["NEWDEV_devIsNew"] = 1
        _, flags = _create([make_current_scan_dict(MAC, scanFavorite=1, scanIsNew=0)])
        assert flags == (1, 0, 0, 0)


class TestCreationTimeOnly:
    def test_existing_device_is_never_modified(self):
        conn = make_db()
        insert_device(conn, MAC, alert_down=1)
        insert_current_scan_row_from_dict(
            conn,
            make_current_scan_dict(MAC, scanFavorite=1, scanStaticIP=1, scanIsNew=1, scanIsArchived=1),
        )
        device_handling.create_new_devices(DummyDB(conn))
        assert _flags(conn, MAC) == (0, 0, 0, 0)

    def test_later_cycle_does_not_change_a_created_device(self):
        conn = make_db()
        insert_current_scan_row_from_dict(conn, make_current_scan_dict(MAC, scanFavorite=1))
        db = DummyDB(conn)
        device_handling.create_new_devices(db)

        conn.execute("DELETE FROM CurrentScan")
        insert_current_scan_row_from_dict(conn, make_current_scan_dict(MAC, scanFavorite=0))
        device_handling.create_new_devices(db)

        assert _flags(conn, MAC)[0] == 1


class TestSeveralPluginsOneMac:
    def test_any_one_wins_over_zero(self):
        _, flags = _create([
            make_current_scan_dict(MAC, scanSourcePlugin="ARPSCAN", scanFavorite=0),
            make_current_scan_dict(MAC, scanSourcePlugin="DOCKER", scanFavorite=1),
        ])
        assert flags[0] == 1

    def test_one_wins_over_null(self):
        _, flags = _create([
            make_current_scan_dict(MAC, scanSourcePlugin="ARPSCAN"),
            make_current_scan_dict(MAC, scanSourcePlugin="DOCKER", scanFavorite=1),
        ])
        assert flags[0] == 1

    def test_null_and_zero_resolve_to_zero_even_with_setting_one(self, newdev):
        newdev["NEWDEV_devFavorite"] = 1
        _, flags = _create([
            make_current_scan_dict(MAC, scanSourcePlugin="ARPSCAN"),
            make_current_scan_dict(MAC, scanSourcePlugin="DOCKER", scanFavorite=0),
        ])
        assert flags[0] == 0

    def test_all_null_falls_back_to_the_setting(self, newdev):
        newdev["NEWDEV_devFavorite"] = 1
        _, flags = _create([
            make_current_scan_dict(MAC, scanSourcePlugin="ARPSCAN"),
            make_current_scan_dict(MAC, scanSourcePlugin="DOCKER"),
        ])
        assert flags[0] == 1

    def test_one_device_created_per_mac(self):
        conn, _ = _create([
            make_current_scan_dict(MAC, scanSourcePlugin="ARPSCAN", scanStaticIP=1),
            make_current_scan_dict(MAC, scanSourcePlugin="DOCKER", scanStaticIP=1),
        ])
        count = conn.execute("SELECT COUNT(*) FROM Devices WHERE devMac = ?", (MAC,)).fetchone()[0]
        assert count == 1

    def test_flags_are_resolved_per_mac(self):
        conn, flags = _create([
            make_current_scan_dict(MAC, scanFavorite=1),
            make_current_scan_dict(OTHER_MAC),
        ])
        assert flags[0] == 1
        assert _flags(conn, OTHER_MAC)[0] == 0


class TestEnrichOnlyRowsDoNotContribute:
    def test_non_creating_row_flags_are_ignored(self):
        _, flags = _create([
            make_current_scan_dict(MAC, scanSourcePlugin="ARPSCAN"),
            make_current_scan_dict(
                MAC, scanSourcePlugin="DOCKER", scanCreatesDevice=0,
                scanFavorite=1, scanStaticIP=1, scanIsNew=1, scanIsArchived=1,
            ),
        ])
        assert flags == (0, 0, 0, 0)


class TestComposesWithQuietMode:
    def test_quiet_and_flags_both_apply(self):
        conn, flags = _create([
            make_current_scan_dict(MAC, scanNotificationMode="quiet", scanFavorite=1, scanStaticIP=1),
        ])
        alerts = conn.execute(
            "SELECT devAlertDown, devAlertEvents FROM Devices WHERE devMac = ?", (MAC,)
        ).fetchone()
        assert (alerts[0], alerts[1]) == (0, 0)
        assert flags[0] == 1 and flags[1] == 1


class TestNewDeviceEventIsNotGatedByFlags:
    @pytest.mark.parametrize("overrides", [
        {"scanIsNew": 0},
        {"scanIsArchived": 1},
        {"scanIsNew": 0, "scanIsArchived": 1},
    ])
    def test_new_device_event_is_still_written(self, overrides):
        conn, _ = _create([make_current_scan_dict(MAC, **overrides)])
        events = conn.execute(
            "SELECT eveEventType FROM Events WHERE eveMac = ?", (MAC,)
        ).fetchall()
        assert [e["eveEventType"] for e in events] == ["New Device"]


class TestScale:
    DEVICES = 1000

    def test_flags_resolve_with_one_query_not_one_per_device(self):
        conn = make_db()
        for index in range(self.DEVICES):
            mac = f"aa:bb:cc:{index // 65536:02x}:{(index // 256) % 256:02x}:{index % 256:02x}"
            insert_current_scan_row_from_dict(
                conn, make_current_scan_dict(mac, scanFavorite=1, scanStaticIP=index % 2)
            )

        statements = []
        conn.set_trace_callback(statements.append)
        device_handling.create_new_devices(DummyDB(conn))
        conn.set_trace_callback(None)

        favorite_reads = [s for s in statements if "scanFavorite" in s]
        assert len(favorite_reads) <= 2, "flag lookup must not run once per device"
        favorites = conn.execute("SELECT COUNT(*) FROM Devices WHERE devFavorite = 1").fetchone()[0]
        statics = conn.execute("SELECT COUNT(*) FROM Devices WHERE devStaticIP = 1").fetchone()[0]
        assert favorites == self.DEVICES
        assert statics == self.DEVICES // 2
