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
                result = in_app.mark_notification_as_read(guid=None)
                if not result.get("success"):
                    record("mark_notification_as_read", result.get("error"))
            except Exception as e:
                record("mark_notification_as_read", e)

        def do_get_unread():
            try:
                in_app.get_unread_notifications()
            except Exception as e:
                record("get_unread_notifications", e)

        def do_delete_one():
            try:
                result = in_app.delete_notification("0")
                if not result.get("success"):
                    record("delete_notification", result.get("error"))
            except Exception as e:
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

        # Content-level check, not just "no exception": locked_notifications_file()
        # and read_notifications_file() both self-heal a corrupt read by resetting
        # to [] and logging rather than raising - which silently destroys every
        # other entry on the next write if that reset ever fires mid-race. 10
        # do_write() threads add one entry each; 10 do_delete_one() threads all
        # target guid "0" (only the first has any effect), so the untouched seed
        # guids "1".."2999" plus 10 new entries must all still be present.
        with open(self._path, "r") as f:
            final = json.load(f)

        guids = [n["guid"] for n in final]
        self.assertEqual(len(final), 3009, f"expected 3009 records, got {len(final)}")
        self.assertNotIn("0", guids, "guid 0 should have been deleted")
        for i in range(1, 3000):
            self.assertIn(str(i), guids, f"guid {i} missing from final notifications file")

    def test_write_is_flushed_before_lock_is_released(self):
        """fcntl.flock is purely advisory - it has no relation to Python's
        own internal write buffering. Releasing the lock before flushing
        would let a concurrent locker (which only waits on the lock, not on
        Python's buffer) observe a truncated file even though the previous
        writer held the lock for the entire write. This pins down the exact
        moment of unlock deterministically, rather than relying on thread
        scheduling to hit the - real but narrow - race window.

        Calls locked_notifications_file() directly (not write_notification(),
        which does a second, separate shared-lock read afterwards for its
        broadcast count - that second lock cycle's own unlock happens after
        the first write's file is already closed and therefore flushed,
        which would mask exactly the moment this test needs to inspect)."""
        with open(self._path, "w") as f:
            json.dump([], f, indent=4)

        observed = {}
        real_flock = in_app.fcntl.flock

        def spying_flock(fd, op):
            if op == in_app.fcntl.LOCK_UN:
                # Independent fd, bypassing any lock, to see what the OS
                # actually has for this file right before the lock is
                # released - not what Python's own buffer thinks it wrote.
                with open(self._path, "r") as independent:
                    observed["raw_content_at_unlock"] = independent.read()
            return real_flock(fd, op)

        with patch("messaging.in_app.fcntl.flock", side_effect=spying_flock):
            in_app.locked_notifications_file(lambda data: data.append({"content": "flush-check"}))

        self.assertIn("raw_content_at_unlock", observed)
        data = json.loads(observed["raw_content_at_unlock"])
        self.assertTrue(any(n.get("content") == "flush-check" for n in data))


if __name__ == "__main__":
    unittest.main()
