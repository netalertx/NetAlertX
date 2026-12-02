"""
Regression guard for server/messaging/in_app.py's user_notifications.json
access - write_notification()/mark_all_notifications_read() take an
fcntl.flock before touching the file, but remove_old(),
mark_notification_as_read(), delete_notification(), delete_notifications(),
and get_unread_notifications() open() it directly with no lock at all.
Concurrent calls from different Flask request threads (a dismiss while a
notification is being written, a bulk mark-all-read while the frontend
polls unread) race against the locked writer's seek(0)+truncate()+dump()
or against each other, so a reader/writer can observe a momentarily-empty
file or a half-written one - exactly "Expecting value: line 1 column 1
(char 0)" and a truncated-mid-dump JSONDecodeError at a large byte offset.
"""

import os
import sys
import json
import tempfile
import shutil
import threading
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "server"))

import messaging.in_app as in_app  # noqa: E402


class TestConcurrentAccessDoesNotCorruptNotificationsFile(unittest.TestCase):
    def setUp(self):
        self._tmpdir = tempfile.mkdtemp()
        self._path = os.path.join(self._tmpdir, "user_notifications.json")
        seed = [
            {"timestamp": str(i), "guid": str(i), "read": 0, "level": "alert", "content": "x" * 50}
            for i in range(3000)
        ]
        with open(self._path, "w") as f:
            json.dump(seed, f, indent=4)

        self._patchers = [
            patch("messaging.in_app.NOTIFICATION_API_FILE", self._path),
            patch("messaging.in_app.broadcast_unread_notifications_count", lambda *a, **k: None),
        ]
        for p in self._patchers:
            p.start()

    def tearDown(self):
        for p in self._patchers:
            p.stop()
        shutil.rmtree(self._tmpdir, ignore_errors=True)

    def test_concurrent_reads_and_writes_never_see_corrupt_json(self):
        """Hammer the real module functions from many threads at once - every
        read of the file (whether via a read-only call or the read-half of a
        read-modify-write call) must see valid JSON the whole time, not a
        transiently-empty or truncated file."""
        errors = []
        errors_lock = threading.Lock()

        def record(label, exc):
            with errors_lock:
                errors.append((label, str(exc)))

        def do_write():
            try:
                in_app.write_notification("concurrent", level="info")
            except Exception as e:
                record("write_notification", e)

        def do_mark_read():
            try:
                in_app.mark_notification_as_read(guid=None)
            except json.JSONDecodeError as e:
                record("mark_notification_as_read", e)

        def do_get_unread():
            try:
                in_app.get_unread_notifications()
            except json.JSONDecodeError as e:
                record("get_unread_notifications", e)

        def do_delete_one():
            try:
                in_app.delete_notification("0")
            except json.JSONDecodeError as e:
                record("delete_notification", e)

        actions = [do_write, do_mark_read, do_get_unread, do_delete_one]
        threads = [threading.Thread(target=actions[i % len(actions)]) for i in range(40)]

        for t in threads:
            t.start()
        for t in threads:
            t.join()

        self.assertEqual(
            errors, [],
            f"concurrent access corrupted {in_app.NOTIFICATION_API_FILE}: {errors[:5]}",
        )

        with open(self._path, "r") as f:
            json.load(f)  # file must still be parseable after the race


if __name__ == "__main__":
    unittest.main()
