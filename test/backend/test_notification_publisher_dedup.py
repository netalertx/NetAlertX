"""
Tests for NotificationInstance.getNew()/markPublished() - per-publisher
delivery dedup via the publishedVia column.

A container restart landing between NotificationInstance.create()'s own
commit and the end-of-cycle setAllProcessed()/clearPendingEmailFlag() batch
(server/__main__.py) leaves a Notifications row stuck at status='new'. The
next cycle creates a second row for the same still-pending events, and
because getNew() returned every status='new' row with no notion of "already
sent", every enabled publisher resent both rows. publishedVia now records,
per row, which publishers have already processed it, so a publisher that
already handled a row doesn't see it again in a later getNew() call.

Run from inside the NetAlertX container, or locally:

    pytest test/backend/test_notification_publisher_dedup.py -v
"""

import sys
import os
import types
import json

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "server"))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from db_test_helpers import make_db, DummyDB, CREATE_NOTIFICATIONS  # noqa: E402

# json2table isn't needed by these tests (only finalize_html()/create() use
# it), but notification_instance.py imports it at module level; it's a real
# requirements.txt dependency, normally installed. Only stub it, for the
# duration of the import below, when genuinely unavailable (e.g. a sandbox
# without the full requirements installed) - stubbing it unconditionally
# would shadow the real package for every other test file sharing this
# pytest session once models.notification_instance is cached in sys.modules.
try:
    import json2table  # noqa: F401
    _json2table_was_stubbed = False
except ImportError:
    _json2table_was_stubbed = True
    _stub = types.ModuleType("json2table")
    _stub.convert = lambda *a, **k: ""
    sys.modules["json2table"] = _stub

from models.notification_instance import NotificationInstance  # noqa: E402

if _json2table_was_stubbed:
    sys.modules.pop("json2table", None)


def _make_db():
    """make_db() plus Notifications, which NotificationInstance.__init__()
    normally creates itself - but every test here builds the instance via
    __new__() to skip __init__'s settings-DB/Logger/template dependencies,
    so the table has to be created here instead."""
    conn = make_db()
    conn.execute(CREATE_NOTIFICATIONS)
    conn.commit()
    return conn


def _notification_instance(conn):
    """Build a NotificationInstance bound to `conn` via DummyDB, bypassing
    __init__ (which needs a live settings DB/Logger/templates) - the same
    pattern test_notification_down_clear_timezone.py already uses."""
    ni = NotificationInstance.__new__(NotificationInstance)
    ni.db = DummyDB(conn)
    return ni


def _insert_notification(conn, guid, status="new", published_via=None, json_val="{}", text="t", html="h"):
    """Insert one Notifications row with the given guid/status/publishedVia
    and placeholder json/text/html content for tests to seed fixtures with."""
    conn.execute(
        """
        INSERT INTO Notifications (guid, dateTimeCreated, dateTimePushed, status, json, text, html, publishedVia, extra)
        VALUES (?, '2026-01-01 00:00:00', '', ?, ?, ?, ?, ?, '')
        """,
        (guid, status, json_val, text, html, published_via),
    )
    conn.commit()


def _published_via(conn, guid):
    """Return the raw publishedVia column value stored for `guid`."""
    row = conn.execute("SELECT publishedVia FROM Notifications WHERE guid = ?", (guid,)).fetchone()
    return row["publishedVia"]


class TestGetNewWithoutPublisherIsUnchanged:
    def test_getNew_without_publisher_returns_all_new_rows_unchanged(self):
        """getNew() called with no publisher argument must still return
        every status='new' row, exactly as it did before publisher
        scoping was added."""
        conn = _make_db()
        _insert_notification(conn, "guid-a")
        _insert_notification(conn, "guid-b", published_via='["SMTP"]')
        _insert_notification(conn, "guid-c", status="processed")

        ni = _notification_instance(conn)
        rows = ni.getNew()

        assert {r["guid"] for r in rows} == {"guid-a", "guid-b"}


class TestGetNewWithPublisherExcludesAlreadyMarkedRows:
    def test_getNew_with_publisher_excludes_already_marked_rows(self):
        """getNew(publisher) must exclude a row already marked published
        for that same publisher, while still returning the other."""
        conn = _make_db()
        _insert_notification(conn, "guid-a")
        _insert_notification(conn, "guid-b")

        ni = _notification_instance(conn)
        ni.markPublished("guid-a", "SMTP")

        rows = ni.getNew("SMTP")

        assert {r["guid"] for r in rows} == {"guid-b"}

    def test_getNew_with_publisher_handles_null_and_empty_existing_value(self):
        """A row with publishedVia NULL or '' (not yet valid JSON) must
        still be returned, not excluded or treated as an error."""
        conn = _make_db()
        _insert_notification(conn, "guid-null", published_via=None)
        _insert_notification(conn, "guid-empty", published_via="")

        ni = _notification_instance(conn)
        rows = ni.getNew("SMTP")

        assert {r["guid"] for r in rows} == {"guid-null", "guid-empty"}


class TestMarkPublishedIsIdempotent:
    def test_mark_published_is_idempotent(self):
        """Calling markPublished() twice for the same (guid, publisher)
        must not duplicate the entry in publishedVia."""
        conn = _make_db()
        _insert_notification(conn, "guid-a")

        ni = _notification_instance(conn)
        ni.markPublished("guid-a", "SMTP")
        ni.markPublished("guid-a", "SMTP")

        assert json.loads(_published_via(conn, "guid-a")) == ["SMTP"]

    def test_mark_published_appends_distinct_publishers(self):
        """markPublished() for two different publishers on the same row
        must append both, not overwrite one with the other."""
        conn = _make_db()
        _insert_notification(conn, "guid-a")

        ni = _notification_instance(conn)
        ni.markPublished("guid-a", "SMTP")
        ni.markPublished("guid-a", "Webhook")

        assert sorted(json.loads(_published_via(conn, "guid-a"))) == ["SMTP", "Webhook"]


class TestMarkPublishedDoesNotTouchOtherColumns:
    def test_mark_published_does_not_touch_json_text_html(self):
        """markPublished() must only ever touch the publishedVia column -
        never json/text/html (the bug the now-removed updatePublishedVia()
        had: a full upsert() from self's never-populated in-memory state
        would have blanked these columns to empty strings)."""
        conn = _make_db()
        _insert_notification(conn, "guid-a", json_val='{"real": "data"}', text="real text", html="<p>real html</p>")

        ni = _notification_instance(conn)
        ni.markPublished("guid-a", "SMTP")

        row = conn.execute("SELECT json, text, html FROM Notifications WHERE guid = ?", ("guid-a",)).fetchone()
        assert row["json"] == '{"real": "data"}'
        assert row["text"] == "real text"
        assert row["html"] == "<p>real html</p>"


class TestTwoPublishersTrackIndependentDedupState:
    def test_two_publishers_track_independent_dedup_state(self):
        """Two publishers independently processing the same batch must not
        interfere with each other's dedup state - marking a row done for
        SMTP must not hide it from Webhook, and vice versa."""
        conn = _make_db()
        _insert_notification(conn, "guid-a")
        _insert_notification(conn, "guid-b")

        ni = _notification_instance(conn)

        # Both publishers initially see both rows.
        assert {r["guid"] for r in ni.getNew("SMTP")} == {"guid-a", "guid-b"}
        assert {r["guid"] for r in ni.getNew("Webhook")} == {"guid-a", "guid-b"}

        # SMTP processes guid-a only.
        ni.markPublished("guid-a", "SMTP")

        # SMTP's next look only sees guid-b; Webhook (which has processed
        # nothing yet) still sees both.
        assert {r["guid"] for r in ni.getNew("SMTP")} == {"guid-b"}
        assert {r["guid"] for r in ni.getNew("Webhook")} == {"guid-a", "guid-b"}

        # Webhook then processes both.
        ni.markPublished("guid-a", "Webhook")
        ni.markPublished("guid-b", "Webhook")

        assert ni.getNew("Webhook") == []
        # SMTP still only has guid-b left, unaffected by Webhook's progress.
        assert {r["guid"] for r in ni.getNew("SMTP")} == {"guid-b"}


class TestRestartScenarioNoDuplicateResend:
    def test_restart_scenario_no_duplicate_resend(self):
        """Reproduces the reported bug's shape: an orphaned row from a
        crashed cycle (already sent by SMTP before the crash, but never
        reached setAllProcessed()) plus a fresh row created by the next
        cycle for the same still-pending events. Without dedup, SMTP's next
        getNew() would return both and resend the orphan. With it, only the
        genuinely-new row comes back."""
        conn = _make_db()
        _insert_notification(conn, "orphan-guid", published_via='["SMTP"]')
        _insert_notification(conn, "fresh-guid")

        ni = _notification_instance(conn)
        rows = ni.getNew("SMTP")

        assert {r["guid"] for r in rows} == {"fresh-guid"}
