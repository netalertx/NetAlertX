"""
Unit tests for server/models/device_instance.py's DeviceInstance model methods.

Covers:
  - DeviceInstance.getAllByName()
  - DeviceInstance.getByMac()
  - DeviceInstance.getAllByMacs()
  - DeviceInstance.importCSV()
"""

import base64
import csv
import io
import sqlite3
import sys
import os
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "server"))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from db_test_helpers import make_app_db, make_db, make_device_dict, insert_device_from_dict
from models.device_instance import DeviceInstance


class TestGetAllByName(unittest.TestCase):
    """devName has no column-level collation (unlike devMac), so getAllByName()
    must apply COLLATE NOCASE itself, and must return every match rather than
    just one - callers (e.g. the dockerdisc plugin's resolve_host_mac()) rely
    on the full set to detect an ambiguous (multiple-match) name."""

    def setUp(self):
        self.conn = make_db()
        devices = [
            make_device_dict("aa:bb:cc:dd:ee:01", devName="docker-host-1"),
            make_device_dict("aa:bb:cc:dd:ee:02", devName="Docker-Host-1"),
            make_device_dict("aa:bb:cc:dd:ee:03", devName="other-host"),
        ]
        for d in devices:
            insert_device_from_dict(self.conn, d)
        self.conn.commit()

    def _instance(self):
        from models.device_instance import DeviceInstance
        inst = DeviceInstance()

        def _fetchall(q, p=()):
            rows = self.conn.execute(q, p).fetchall()
            return [dict(r) for r in rows]
        inst._fetchall = _fetchall
        return inst

    def test_case_insensitive_match_returns_all_ambiguous_rows(self):
        inst = self._instance()
        results = inst.getAllByName("docker-host-1")
        macs = {r["devMac"] for r in results}
        self.assertEqual(macs, {"aa:bb:cc:dd:ee:01", "aa:bb:cc:dd:ee:02"})

    def test_case_insensitive_match_different_case_query(self):
        inst = self._instance()
        results = inst.getAllByName("OTHER-HOST")
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["devMac"], "aa:bb:cc:dd:ee:03")

    def test_no_match_returns_empty_list(self):
        inst = self._instance()
        results = inst.getAllByName("does-not-exist")
        self.assertEqual(results, [])


class TestGetByMac(unittest.TestCase):
    """devMac is declared COLLATE NOCASE at the column level (unlike
    devName), so getByMac() relies on the schema rather than applying its
    own COLLATE clause - this exercises that guarantee against a real
    SQLite connection, not a mock."""

    def setUp(self):
        self.conn = make_db()
        insert_device_from_dict(self.conn, make_device_dict("aa:bb:cc:dd:ee:ff"))
        self.conn.commit()

    def _instance(self):
        from models.device_instance import DeviceInstance
        inst = DeviceInstance()

        def _fetchone(q, p=()):
            row = self.conn.execute(q, p).fetchone()
            return dict(row) if row else None
        inst._fetchone = _fetchone
        return inst

    def test_case_insensitive_match(self):
        inst = self._instance()
        result = inst.getByMac("AA:BB:CC:DD:EE:FF")
        self.assertIsNotNone(result)
        self.assertEqual(result["devMac"], "aa:bb:cc:dd:ee:ff")

    def test_no_match_returns_none(self):
        inst = self._instance()
        self.assertIsNone(inst.getByMac("00:00:00:00:00:00"))


class TestGetAllByMacs(unittest.TestCase):
    """One query for a batch of MACs - added for callers (e.g. WIFICANARY's
    known-device-turned-rogue check) that would otherwise call getByMac()
    once per item in a loop, one DB round-trip each."""

    def setUp(self):
        self.conn = make_db()
        insert_device_from_dict(self.conn, make_device_dict("aa:bb:cc:dd:ee:01", devName="host-1"))
        insert_device_from_dict(self.conn, make_device_dict("aa:bb:cc:dd:ee:02", devName="host-2"))
        self.conn.commit()

    def _instance(self):
        from models.device_instance import DeviceInstance
        inst = DeviceInstance()

        def _fetchall(q, p=()):
            rows = self.conn.execute(q, p).fetchall()
            return [dict(r) for r in rows]
        inst._fetchall = _fetchall
        return inst

    def test_returns_dict_keyed_by_lowercased_mac(self):
        inst = self._instance()
        result = inst.getAllByMacs(["AA:BB:CC:DD:EE:01", "aa:bb:cc:dd:ee:02"])
        self.assertEqual(set(result.keys()), {"aa:bb:cc:dd:ee:01", "aa:bb:cc:dd:ee:02"})
        self.assertEqual(result["aa:bb:cc:dd:ee:01"]["devName"], "host-1")

    def test_unmatched_mac_simply_absent_from_result(self):
        inst = self._instance()
        result = inst.getAllByMacs(["aa:bb:cc:dd:ee:01", "00:00:00:00:00:00"])
        self.assertEqual(set(result.keys()), {"aa:bb:cc:dd:ee:01"})

    def test_duplicate_macs_collapsed_to_one_query_param(self):
        inst = self._instance()
        result = inst.getAllByMacs(["aa:bb:cc:dd:ee:01", "aa:bb:cc:dd:ee:01"])
        self.assertEqual(set(result.keys()), {"aa:bb:cc:dd:ee:01"})

    def test_empty_input_returns_empty_dict_without_querying(self):
        inst = self._instance()
        inst._fetchall = lambda q, p=(): (_ for _ in ()).throw(AssertionError("should not query"))
        self.assertEqual(inst.getAllByMacs([]), {})

    def test_blank_entries_are_filtered_out(self):
        inst = self._instance()
        result = inst.getAllByMacs(["aa:bb:cc:dd:ee:01", "", None])
        self.assertEqual(set(result.keys()), {"aa:bb:cc:dd:ee:01"})


class TestImportCsv(unittest.TestCase):
    """importCSV() replaces all devices, but only if the whole CSV fits. Uses
    a database file with the real schema, as constraints matter here."""

    def setUp(self):
        """Create a database with three devices and export them."""
        tmp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(tmp_dir.cleanup)
        db_path = os.path.join(tmp_dir.name, "app.db")
        patcher = patch("database.fullDbPath", db_path)
        patcher.start()
        self.addCleanup(patcher.stop)

        self.conn = make_app_db(db_path)
        self.addCleanup(self.conn.close)
        for i in (1, 2, 3):
            self._insert_device(f"aa:bb:cc:dd:ee:0{i}", devName=f"host-{i}", devComments='first line, "quoted"')
        self.before = self._devices()
        self.csv = self._instance().exportDevices("csv")["content"]

    def _instance(self):
        """Return a DeviceInstance that uses the test database."""
        return DeviceInstance()

    def _insert_device(self, mac, **overrides):
        """Insert a device. The real schema only allows 0 or 1 for devStaticIP."""
        insert_device_from_dict(self.conn, make_device_dict(mac, devStaticIP=0, **overrides))

    def _devices(self):
        """Return all rows of Devices, with NULL as an empty string like in a CSV."""
        rows = self.conn.execute("SELECT * FROM Devices ORDER BY devMac").fetchall()
        return [tuple("" if value is None else value for value in row) for row in rows]

    def _import(self, text):
        """Import the text the way the Maintenance page does."""
        return self._instance().importCSV(json_content=base64.b64encode(text.encode("utf-8")))

    def _assert_rejected(self, text, expected_error):
        """The import must fail with this error and leave the devices alone."""
        result = self._import(text)
        self.assertEqual(self._devices(), self.before)
        self.assertFalse(result["success"])
        self.assertIn(expected_error, result["error"])

    def test_exported_csv_replaces_all_devices(self):
        """Importing an exported CSV restores exactly the exported devices."""
        self.conn.execute("UPDATE Devices SET devName = 'renamed' WHERE devMac LIKE '%01'")
        self._insert_device("aa:bb:cc:dd:ee:04")

        self.assertEqual(self._import(self.csv), {"success": True, "inserted": 3, "skipped_lines": []})
        self.assertEqual(self._devices(), self.before)

    def test_byte_order_mark_and_empty_lines_are_accepted(self):
        """A byte order mark is ignored, and empty lines are skipped and reported."""
        empty_row = "," * (len(self.csv.splitlines()[0].split(",")) - 1)
        result = self._import("\ufeff" + self.csv + "\r\n" + empty_row + "\r\n")
        self.assertEqual(result, {"success": True, "inserted": 3, "skipped_lines": [4, 5]})
        self.assertEqual(self._devices(), self.before)

    def test_missing_optional_columns_get_their_defaults(self):
        """A CSV from an older version lacks the columns that were added later."""
        rows = csv.DictReader(io.StringIO(self.csv))
        columns = ["devMac", "devName", "devFirstConnection", "devLastConnection", "devLastIP"]
        out = io.StringIO()
        writer = csv.DictWriter(out, columns, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)

        self.assertEqual(self._import(out.getvalue())["inserted"], 3)
        rows = self.conn.execute("SELECT devName, devScan, devVlan FROM Devices ORDER BY devMac").fetchall()
        self.assertEqual(rows, [("host-1", 1, None), ("host-2", 1, None), ("host-3", 1, None)])

    def test_semicolons_are_rejected(self):
        """A CSV saved with semicolons is refused."""
        out = io.StringIO()
        csv.writer(out, delimiter=";").writerows(csv.reader(io.StringIO(self.csv)))
        self._assert_rejected(out.getvalue(), "separated by commas")

    def test_unknown_column_is_rejected(self):
        """The error names a column that the Devices table lacks."""
        self._assert_rejected(self.csv.replace("devLastIP", "dev_LastIP", 1), "dev_LastIP")

    def test_line_with_missing_value_is_rejected(self):
        """The error names a line with fewer values than the header."""
        self._assert_rejected(self.csv.replace('"host-2",', ""), "Line 3 has")

    def test_line_refused_by_the_database_is_rejected(self):
        """The error names a line that violates a constraint, here a duplicate MAC."""
        self._assert_rejected(self.csv.replace("ee:03", "ee:02"), "Line 4 could not be imported")

    def test_header_without_devices_is_rejected(self):
        """A CSV without any device is refused."""
        self._assert_rejected(self.csv.splitlines()[0], "contains no devices")

    def test_unreadable_csv_is_rejected(self):
        """The csv module refuses very long values."""
        self._assert_rejected(self.csv.replace("host-3", "x" * (csv.field_size_limit() + 1)), "could not be read")

    def test_failed_commit_is_rolled_back_and_releases_the_database(self):
        """After a failed commit the old devices remain and other connections can write."""
        with patch("database.RetryingConnection.commit", side_effect=sqlite3.OperationalError("disk I/O error")):
            self._assert_rejected(self.csv.replace("host-1", "renamed"), "disk I/O error")
        self.conn.execute("PRAGMA busy_timeout = 0")
        self.conn.execute("UPDATE Devices SET devName = 'still writable'")


if __name__ == "__main__":
    unittest.main()
