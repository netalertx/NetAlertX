"""
Tests for resolve_duplicate_identities() in process_plugin_events() - what
happens when two or more events in the same plugin run resolve to the same
idsHash (same sanitized primaryId + secondaryId).

Originally (Sept 2026), this was a fatal guard: any such collision rejected
the whole run's batch, persisting nothing, logging once. That was meant to
catch a plugin script bug duplicating its own output within one run. It
turned out to also fire on a completely legitimate case once SYNC entered the
picture: a hub whose own schedule is slower than a SYNC node's delivery
cadence accumulates more than one backlog file from that node between its own
runs, and decode_and_rename_files() processes all of them in one pass - the
same node reporting the same device across two backlog files is normal, not a
bug, but it collided on idsHash exactly like the thing the guard was built to
catch. Worse, because the guard rejected the *entire* batch rather than just
the colliding identity, it took every *other* device in that cycle's batch
down with it - sync-sourced or purely local, related to the backlog or not.

Fixed by never rejecting: pick a deterministic winner for a colliding group,
log every loser, and let every other device in the batch persist normally.
Local wins over sync (a node's own direct observation is authoritative over
a remote node's view of the same device); otherwise the most recently
reported (`dateTimeChanged`) entry wins, with list order as the final
tie-break for an exact timestamp tie.

Run from inside the NetAlertX container - server/plugin.py isn't importable
standalone outside it (real conf/database/api imports).

    pytest "test/server/test_plugin_identity_collision.py" -v
"""

import os
import sys

import pytest

# ---------------------------------------------------------------------------
# Path setup
# ---------------------------------------------------------------------------
INSTALL_PATH = os.getenv("NETALERTX_APP", "/app")
sys.path.extend([f"{INSTALL_PATH}/server/plugins", f"{INSTALL_PATH}/server"])

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from db_test_helpers import (  # noqa: E402
    make_plugin_db,
    make_plugin_dict,
    make_plugin_event_row,
    seed_plugin_object,
    plugin_objects_rows,
)

import plugin as plugin_module  # noqa: E402
from plugin import process_plugin_events  # noqa: E402

PREFIX = "TESTPLG"


@pytest.fixture
def plugin_db():
    """Yield a (PluginFakeDB, connection) backed by an in-memory SQLite database."""
    db, conn = make_plugin_db()
    yield db, conn
    conn.close()


def _no_report_on(key, default=""):
    """Monkeypatch target: return empty REPORT_ON so no events are generated."""
    if key.endswith("_REPORT_ON"):
        return []
    return default


class TestCollisionResolvesToWinnerNeverRejectsBatch:
    """The core behavior change: a colliding identity resolves to one winner
    instead of discarding the whole run."""

    def test_identical_colliding_events_persist_once(self, plugin_db, monkeypatch):
        """Two events for the same identity with identical data (the common
        SYNC backlog case - the same node's two accumulated files both
        reporting the same, unchanged device) - no real ambiguity, keep one."""
        db, conn = plugin_db
        monkeypatch.setattr("plugin.get_setting_value", _no_report_on)

        plugin = make_plugin_dict(PREFIX)
        events = [
            make_plugin_event_row(PREFIX, "device_A", secondary_id="sec", watched1="v1"),
            make_plugin_event_row(PREFIX, "device_A", secondary_id="sec", watched1="v1"),
        ]

        process_plugin_events(db, plugin, events)

        rows = plugin_objects_rows(conn, PREFIX)
        assert len(rows) == 1
        assert rows[0][2] == "device_A"

    def test_differing_colliding_events_most_recent_wins(self, plugin_db, monkeypatch):
        db, conn = plugin_db
        monkeypatch.setattr("plugin.get_setting_value", _no_report_on)

        plugin = make_plugin_dict(PREFIX)
        events = [
            make_plugin_event_row(
                PREFIX, "device_A", secondary_id="sec", watched1="older",
                changed="2026-01-01 00:00:00",
            ),
            make_plugin_event_row(
                PREFIX, "device_A", secondary_id="sec", watched1="newer",
                changed="2026-01-01 00:05:00",
            ),
        ]

        process_plugin_events(db, plugin, events)

        rows = plugin_objects_rows(conn, PREFIX)
        assert len(rows) == 1
        assert rows[0][6] == "newer"  # watchedValue1

    def test_unrelated_device_in_same_batch_survives_a_collision(self, plugin_db, monkeypatch):
        """The whole point of the fix: a collision between two unrelated
        identities must never collateral-damage a third, uninvolved device in
        the same batch - this is what "reject the whole batch" used to break."""
        db, conn = plugin_db
        monkeypatch.setattr("plugin.get_setting_value", _no_report_on)

        plugin = make_plugin_dict(PREFIX)
        events = [
            make_plugin_event_row(PREFIX, "device_A", secondary_id="sec", watched1="v1"),
            make_plugin_event_row(PREFIX, "device_A", secondary_id="sec", watched1="v2"),
            make_plugin_event_row(PREFIX, "device_C", watched1="unrelated"),
        ]

        process_plugin_events(db, plugin, events)

        ids = {r[2] for r in plugin_objects_rows(conn, PREFIX)}
        assert "device_C" in ids, "an unrelated device must survive a collision elsewhere in the batch"

    def test_collision_does_not_touch_preexisting_objects(self, plugin_db, monkeypatch):
        db, conn = plugin_db
        monkeypatch.setattr("plugin.get_setting_value", _no_report_on)

        cur = conn.cursor()
        seed_plugin_object(cur, PREFIX, "existing_device", watched1="val1",
                           status="watched-not-changed")
        conn.commit()

        plugin = make_plugin_dict(PREFIX)
        events = [
            make_plugin_event_row(PREFIX, "device_A", secondary_id="sec"),
            make_plugin_event_row(PREFIX, "device_A", secondary_id="sec"),
        ]

        process_plugin_events(db, plugin, events)

        rows = plugin_objects_rows(conn, PREFIX)
        ids = {r[2] for r in rows}
        assert "existing_device" in ids
        assert "device_A" in ids, "the colliding identity itself must still resolve and persist, not just survive unrelated rows"

    def test_collision_logs_the_loser(self, plugin_db, monkeypatch):
        db, conn = plugin_db
        monkeypatch.setattr("plugin.get_setting_value", _no_report_on)
        calls = []
        monkeypatch.setattr(plugin_module, "mylog", lambda level, msg: calls.append((level, msg)))

        plugin = make_plugin_dict(PREFIX)
        # Explicit, ordered timestamps so the discarded entry (the older one,
        # "v1") is deterministic by the most-recent-wins rule, not by
        # incidentally relying on the list-order tie-break.
        events = [
            make_plugin_event_row(
                PREFIX, "device_A", secondary_id="sec", watched1="v1",
                changed="2026-01-01 00:00:00",
            ),
            make_plugin_event_row(
                PREFIX, "device_A", secondary_id="sec", watched1="v2",
                changed="2026-01-01 00:05:00",
            ),
        ]

        process_plugin_events(db, plugin, events)

        assert any(
            "identity collision" in str(msg) and "discarding" in str(msg) and "v1" in str(msg)
            for _level, msg in calls
        ), "the discarded entry (v1, the older one) must be logged by value, not silently dropped"


class TestCrossSourceDuplicateLocalWins:
    """A hub's own local collection and a SYNC-relayed node both reporting the
    same real device in one cycle - the common case whenever they share
    network visibility. idsHash doesn't encode syncHubNodeName, so this
    collides exactly like the backlog case above; local must win."""

    def test_local_and_sync_event_for_same_device_both_persist(self, plugin_db, monkeypatch):
        db, conn = plugin_db
        monkeypatch.setattr("plugin.get_setting_value", _no_report_on)

        plugin = make_plugin_dict(PREFIX)
        events = [
            make_plugin_event_row(PREFIX, "device_A", sync_hub_node_name=None),
            make_plugin_event_row(PREFIX, "device_A", sync_hub_node_name="Node_1"),
            make_plugin_event_row(PREFIX, "device_B"),
        ]

        process_plugin_events(db, plugin, events)

        rows = plugin_objects_rows(conn, PREFIX)
        ids = {r[2] for r in rows}
        assert ids == {"device_A", "device_B"}

    def test_local_event_wins_when_local_and_sync_disagree(self, plugin_db, monkeypatch):
        """Local wins regardless of timestamp - a node's own direct
        observation is authoritative over a remote node's view of it, even if
        the remote event happens to be more recent."""
        db, conn = plugin_db
        monkeypatch.setattr("plugin.get_setting_value", _no_report_on)

        plugin = make_plugin_dict(PREFIX)
        events = [
            make_plugin_event_row(
                PREFIX, "device_A", watched1="local-value",
                sync_hub_node_name=None, changed="2026-01-01 00:00:00",
            ),
            make_plugin_event_row(
                PREFIX, "device_A", watched1="sync-value",
                sync_hub_node_name="Node_1", changed="2026-01-01 00:05:00",
            ),
        ]

        process_plugin_events(db, plugin, events)

        rows = plugin_objects_rows(conn, PREFIX)
        assert len(rows) == 1
        assert rows[0][6] == "local-value"

    def test_two_sync_nodes_reporting_same_device_most_recent_wins(self, plugin_db, monkeypatch):
        """Two different SYNC nodes reporting the same device (e.g. it's
        visible from both node segments) - no local entry to prefer, so this
        falls back to the same most-recent-wins rule as a same-node backlog
        collision."""
        db, conn = plugin_db
        monkeypatch.setattr("plugin.get_setting_value", _no_report_on)

        plugin = make_plugin_dict(PREFIX)
        events = [
            make_plugin_event_row(
                PREFIX, "device_A", watched1="v1",
                sync_hub_node_name="Node_1", changed="2026-01-01 00:00:00",
            ),
            make_plugin_event_row(
                PREFIX, "device_A", watched1="v2",
                sync_hub_node_name="Node_2", changed="2026-01-01 00:05:00",
            ),
        ]

        process_plugin_events(db, plugin, events)

        rows = plugin_objects_rows(conn, PREFIX)
        assert len(rows) == 1
        assert rows[0][6] == "v2"


class TestNoCollisionBehavesAsBefore:
    def test_distinct_events_persist_normally(self, plugin_db, monkeypatch):
        db, conn = plugin_db
        monkeypatch.setattr("plugin.get_setting_value", _no_report_on)

        plugin = make_plugin_dict(PREFIX)
        events = [
            make_plugin_event_row(PREFIX, "device_A"),
            make_plugin_event_row(PREFIX, "device_B"),
        ]

        process_plugin_events(db, plugin, events)

        rows = plugin_objects_rows(conn, PREFIX)
        ids = {r[2] for r in rows}
        assert ids == {"device_A", "device_B"}

    def test_concatenation_boundary_shift_is_not_a_false_collision(self, plugin_db, monkeypatch):
        """idsHash hashes the (primaryId, secondaryId) pair, not their string
        concatenation - ("ab", "c") and ("a", "bc") both concatenate to "abc",
        which would wrongly hash identically and trip the collision guard,
        rejecting a legitimate batch that has no real duplicate in it."""
        db, conn = plugin_db
        monkeypatch.setattr("plugin.get_setting_value", _no_report_on)

        plugin = make_plugin_dict(PREFIX)
        events = [
            make_plugin_event_row(PREFIX, "ab", secondary_id="c"),
            make_plugin_event_row(PREFIX, "a", secondary_id="bc"),
        ]

        process_plugin_events(db, plugin, events)

        rows = plugin_objects_rows(conn, PREFIX)
        pairs = {(r[2], r[3]) for r in rows}  # (objectPrimaryId, objectSecondaryId)
        assert pairs == {("ab", "c"), ("a", "bc")}

    def test_event_matching_a_preexisting_object_is_not_a_collision(self, plugin_db, monkeypatch):
        """The collision check only compares events against each other, not
        against pre-existing Plugins_Objects rows - matching an existing
        object is the normal "exists" path, not a collision."""
        db, conn = plugin_db
        monkeypatch.setattr("plugin.get_setting_value", _no_report_on)

        cur = conn.cursor()
        seed_plugin_object(cur, PREFIX, "device_A", watched1="val1",
                           status="watched-not-changed")
        conn.commit()

        plugin = make_plugin_dict(PREFIX)
        events = [make_plugin_event_row(PREFIX, "device_A", watched1="val1")]

        process_plugin_events(db, plugin, events)

        rows = plugin_objects_rows(conn, PREFIX)
        assert len(rows) == 1
        assert rows[0][2] == "device_A"
