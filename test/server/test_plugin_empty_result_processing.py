"""
Tests for execute_plugin()'s handling of a script plugin that runs
successfully but legitimately finds zero entries this cycle, and for
distinguishing this node's own (possibly stale) local rows from node-sync
rows received from another NetAlertX instance via the SYNC plugin.

Before this fix, execute_plugin() treated "zero output rows" as a single
case, whether caused by a crashed/timed-out subprocess or by a script that
ran to completion and legitimately found nothing. That meant
process_plugin_events() was skipped whenever a script plugin's result
normalized to zero rows, so previously-tracked objects never transitioned to
"missing-in-last-scan" when everything that plugin was tracking disappeared
at once (e.g. the omada_sdn_openapi plugin's include_offline filter making
every device at a site offline at the same time).

A follow-up fix found that a naive "discard everything on a local crash"
gate also discarded legitimate node-sync rows that have nothing to do with
this node's own subprocess health. _trusted_script_sql_params() isolates
that filtering decision, and _plugin_produced_no_output() isolates the
gating decision, so both are directly testable without mocking
subprocess/file I/O.
"""

import sys
import os
import time

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from db_test_helpers import (  # noqa: E402
    make_plugin_db,
    make_plugin_dict,
    make_plugin_event_row,
    seed_plugin_object,
    plugin_objects_rows,
    plugin_events_rows,
)

from plugin import (  # noqa: E402
    process_plugin_events,
    _plugin_produced_no_output,
    _trusted_script_sql_params,
)

PREFIX = "TESTPLG"


@pytest.fixture
def plugin_db():
    db, conn = make_plugin_db()
    yield db, conn
    conn.close()


class TestTrustedScriptSqlParams:
    """Pure truth-table coverage for the local/node-sync filtering helper.

    sql_params reaching _plugin_produced_no_output() is assumed pre-filtered by this
    function, so these cases are what actually enforces "a crashed local subprocess
    discards its own stale rows but never a remote node's legitimate ones."""

    def test_crashed_subprocess_discards_local_rows(self):
        assert _trusted_script_sql_params([("local-row",)], [], subprocess_ok=False) == []

    def test_healthy_subprocess_keeps_local_rows(self):
        assert _trusted_script_sql_params([("local-row",)], [], subprocess_ok=True) == [("local-row",)]

    def test_crashed_local_subprocess_still_keeps_node_sync_rows(self):
        """A node-sync row has nothing to do with this node's own subprocess health -
        it must survive a local crash, not be discarded alongside stale local rows."""
        assert _trusted_script_sql_params([], [("node-row",)], subprocess_ok=False) == [("node-row",)]

    def test_crashed_local_subprocess_discards_only_local_half_of_a_mixed_result(self):
        result = _trusted_script_sql_params([("local-row",)], [("node-row",)], subprocess_ok=False)
        assert result == [("node-row",)]


class TestPluginProducedNoOutput:
    """Pure truth-table coverage for the gating helper, given already-filtered sql_params."""

    def test_crashed_script_subprocess_with_nothing_left_is_no_output(self):
        assert _plugin_produced_no_output("script", [], subprocess_ok=False) is True

    def test_successful_script_run_with_zero_entries_is_not_no_output(self):
        """A script that completed without crashing but found nothing must
        still be allowed to reach process_plugin_events()."""
        assert _plugin_produced_no_output("script", [], subprocess_ok=True) is False

    def test_node_sync_rows_surviving_a_local_crash_are_not_no_output(self):
        """Once _trusted_script_sql_params() has already dropped the stale local
        rows, any row still present (necessarily a node-sync row) is trustworthy
        regardless of this node's own subprocess_ok - it must reach
        process_plugin_events(), not be discarded a second time here."""
        assert _plugin_produced_no_output("script", [("node-row",)], subprocess_ok=False) is False

    def test_successful_script_run_with_entries_is_not_no_output(self):
        assert _plugin_produced_no_output("script", [("row",)], subprocess_ok=True) is False

    def test_non_script_plugin_behavior_is_unchanged(self):
        """app-db-query/sqlite-db-query have no subprocess step and already
        return early on failure - zero rows must still mean "skip", exactly
        like before this fix."""
        assert _plugin_produced_no_output("app-db-query", [], subprocess_ok=True) is True
        assert _plugin_produced_no_output("sqlite-db-query", [], subprocess_ok=True) is True


class TestProcessPluginEventsWithEmptyList:
    """Validates the assumption the gating fix relies on: calling
    process_plugin_events() with an empty events list is what actually
    produces the "missing-in-last-scan" transition for existing objects."""

    def test_empty_events_marks_existing_object_missing(self, plugin_db):
        db, conn = plugin_db
        cur = conn.cursor()
        seed_plugin_object(cur, PREFIX, "aa:bb:cc:dd:ee:01", status="watched-not-changed")
        conn.commit()

        plugin = make_plugin_dict(PREFIX)
        process_plugin_events(db, plugin, [])

        rows = plugin_objects_rows(conn, PREFIX)
        assert len(rows) == 1
        assert rows[0][10] == "missing-in-last-scan"  # "status" column

    def test_already_missing_object_is_not_remarked_changed(self, plugin_db):
        db, conn = plugin_db
        cur = conn.cursor()
        seed_plugin_object(cur, PREFIX, "aa:bb:cc:dd:ee:02", status="missing-in-last-scan")
        conn.commit()

        plugin = make_plugin_dict(PREFIX)
        process_plugin_events(db, plugin, [])

        row = plugin_objects_rows(conn, PREFIX)[0]
        assert row[10] == "missing-in-last-scan"  # "status" column


class TestLocalCollectionOkGatesMissingTransitionBySource:
    """Reconciliation must not mark a previously-tracked LOCAL object missing when
    this cycle's local collection failed - we have no trustworthy information about
    it this cycle, not evidence it's actually gone. A remote (SYNC-delivered) object
    reported this same cycle is unaffected by the local node's own subprocess health
    and must still reconcile normally."""

    def test_local_object_unchanged_when_local_collection_failed_but_remote_data_arrived(self, plugin_db):
        db, conn = plugin_db
        cur = conn.cursor()
        seed_plugin_object(cur, PREFIX, "aa:bb:cc:dd:ee:01", status="watched-not-changed", sync_hub_node_name=None)
        seed_plugin_object(cur, PREFIX, "aa:bb:cc:dd:ee:02", status="watched-not-changed", sync_hub_node_name="Node_1")
        conn.commit()

        # Simulates execute_plugin() calling _trusted_script_sql_params() with the
        # local subprocess crashed - no local rows survive the filter, only a valid
        # remote row for the already-tracked Node_1 object.
        remote_event = make_plugin_event_row(PREFIX, "aa:bb:cc:dd:ee:02", sync_hub_node_name="Node_1")

        plugin = make_plugin_dict(PREFIX)
        process_plugin_events(db, plugin, [remote_event], local_collection_ok=False)

        rows = {row[2]: row for row in plugin_objects_rows(conn, PREFIX)}  # keyed by objectPrimaryId
        assert rows["aa:bb:cc:dd:ee:01"][10] == "watched-not-changed", (
            "local object must be left untouched when local collection failed this cycle"
        )
        assert rows["aa:bb:cc:dd:ee:02"][10] == "watched-not-changed", (
            "remote object reported this cycle must still reconcile normally"
        )

    def test_local_object_still_marked_missing_when_local_collection_succeeded(self, plugin_db):
        """Regression guard: the gate above must not suppress the normal
        missing-transition when local collection actually succeeded this cycle."""
        db, conn = plugin_db
        cur = conn.cursor()
        seed_plugin_object(cur, PREFIX, "aa:bb:cc:dd:ee:01", status="watched-not-changed", sync_hub_node_name=None)
        conn.commit()

        plugin = make_plugin_dict(PREFIX)
        process_plugin_events(db, plugin, [], local_collection_ok=True)

        row = plugin_objects_rows(conn, PREFIX)[0]
        assert row[10] == "missing-in-last-scan"

    def test_preserved_new_status_local_object_is_not_duplicated(self, plugin_db):
        """A local object created last cycle (status="new", persisted literally as
        "new" since it hasn't yet been reconfirmed by a second successful local
        cycle) must not be re-inserted as a second row when preserved untouched -
        Plugins_Objects has no UNIQUE constraint on (plugin, objectPrimaryId,
        objectSecondaryId), only an autoincrement index, so a plain re-INSERT of an
        unmodified "new" object silently creates a duplicate row rather than
        failing loudly."""
        db, conn = plugin_db
        cur = conn.cursor()
        seed_plugin_object(cur, PREFIX, "aa:bb:cc:dd:ee:01", status="new", sync_hub_node_name=None)
        seed_plugin_object(cur, PREFIX, "aa:bb:cc:dd:ee:02", status="watched-not-changed", sync_hub_node_name="Node_1")
        conn.commit()

        remote_event = make_plugin_event_row(PREFIX, "aa:bb:cc:dd:ee:02", sync_hub_node_name="Node_1")

        plugin = make_plugin_dict(PREFIX)
        process_plugin_events(db, plugin, [remote_event], local_collection_ok=False)

        rows = plugin_objects_rows(conn, PREFIX)
        local_rows = [r for r in rows if r[2] == "aa:bb:cc:dd:ee:01"]
        assert len(local_rows) == 1, "preserved local object must not be duplicated"
        assert local_rows[0][10] == "new"

    def test_remote_event_matching_a_preserved_local_identity_is_still_persisted(self, plugin_db):
        """idsHash is hash(primaryId, secondaryId) - it doesn't encode
        syncHubNodeName, so a remote SYNC row reporting the exact same device
        identity a local object was previously tracked under collides with the
        preserved-local-object skip. The merge loop correctly replaces
        pluginObjects[index] with the fresh, remote-sourced merged object before
        the persistence loop runs - that update must survive into the DB, not be
        discarded just because it shares an idsHash with the untouched-local-object
        case preserved_local_hashes exists to protect."""
        db, conn = plugin_db
        cur = conn.cursor()
        seed_plugin_object(cur, PREFIX, "aa:bb:cc:dd:ee:04", status="missing-in-last-scan", sync_hub_node_name=None)
        conn.commit()

        remote_event = make_plugin_event_row(PREFIX, "aa:bb:cc:dd:ee:04", sync_hub_node_name="Node_1")

        plugin = make_plugin_dict(PREFIX)
        process_plugin_events(db, plugin, [remote_event], local_collection_ok=False)

        rows = plugin_objects_rows(conn, PREFIX)
        assert len(rows) == 1, "the merged object must still be persisted, not discarded"
        assert rows[0][10] == "watched-not-changed", "a fresh remote report must update the stale status"
        assert rows[0][14] == "Node_1", "the merged object must carry the remote event's syncHubNodeName"


class TestProcessPluginEventsStaysLinearAtScale:
    """Regression guard for the O(N*M) -> O(N+M) rewrite: process_plugin_events()
    used four separate any()/nested-loop passes to match objects by idsHash,
    despite every object already carrying that hash precomputed. At production
    scale (10k+ devices, tens of thousands of Plugins_Objects rows for one
    plugin) that quadratic cost is a real, standing cost paid on every plugin
    run - invisible in a test with a handful of fixture objects, which is why
    this test uses a count large enough to actually discriminate: a quadratic
    implementation takes several seconds here, a linear one takes well under one."""

    def test_large_mixed_reconciliation_completes_quickly_and_correctly(self, plugin_db):
        db, conn = plugin_db
        cur = conn.cursor()
        n = 4000

        for i in range(n):
            seed_plugin_object(cur, PREFIX, f"aa:bb:cc:dd:{i:04x}", status="watched-not-changed", watched1="v")
        conn.commit()

        events = []
        # first half: unchanged -> stays watched-not-changed
        for i in range(n // 2):
            events.append(make_plugin_event_row(PREFIX, f"aa:bb:cc:dd:{i:04x}", watched1="v"))
        # second half of existing objects gets no event at all -> missing-in-last-scan
        # brand new identities -> status "new"
        for i in range(n, n + n // 2):
            events.append(make_plugin_event_row(PREFIX, f"aa:bb:cc:dd:{i:04x}", watched1="v"))

        plugin = make_plugin_dict(PREFIX)

        start = time.perf_counter()
        process_plugin_events(db, plugin, events)
        elapsed = time.perf_counter() - start

        assert elapsed < 3.0, (
            f"process_plugin_events() took {elapsed:.2f}s for {n} objects / {len(events)} events - "
            "this should complete in well under a second; a multi-second runtime here means a "
            "quadratic any()/nested-loop pattern has crept back in"
        )

        rows = {row[2]: row for row in plugin_objects_rows(conn, PREFIX)}
        assert len(rows) == n + n // 2
        assert rows[f"aa:bb:cc:dd:{0:04x}"][10] == "watched-not-changed"
        assert rows[f"aa:bb:cc:dd:{(n // 2):04x}"][10] == "missing-in-last-scan"
        assert rows[f"aa:bb:cc:dd:{n:04x}"][10] == "new"


class TestStaleDuplicateIdsHashDoesNotReinsertForever:
    """Plugins_Objects has no UNIQUE constraint on (plugin, objectPrimaryId,
    objectSecondaryId) - only an autoincrement index - so two rows can already
    share an identity (and therefore an idsHash) from data that predates this
    file's other dedup fixes, or any other bug not yet identified.
    object_index_by_hash's dict comprehension keeps only one index per
    idsHash, so a duplicate the dict doesn't point to is never looked up by
    the merge loop. If that duplicate's frozen status happens to be "new",
    nothing else in the reconciliation logic ever changes it - the
    persistence loop's plain `status == "new"` check has no way to tell "a
    freshly-discovered event object with no DB row yet" (index == 0, a real
    insert) apart from "an existing DB row that happens to still say new"
    (a real index already assigned), so it would re-INSERT that same stored
    row as a brand new copy on every single cycle, forever."""

    def test_stale_duplicate_new_row_is_updated_not_reinserted_across_cycles(self, plugin_db):
        db, conn = plugin_db
        cur = conn.cursor()
        # Two pre-existing rows sharing the same identity (hence idsHash) -
        # simulates a duplicate already present in Plugins_Objects.
        seed_plugin_object(cur, PREFIX, "aa:bb:cc:dd:ee:09", status="new", watched1="orig")
        seed_plugin_object(cur, PREFIX, "aa:bb:cc:dd:ee:09", status="watched-not-changed", watched1="orig")
        conn.commit()

        before_count = len(plugin_objects_rows(conn, PREFIX))
        assert before_count == 2

        plugin = make_plugin_dict(PREFIX)
        event = make_plugin_event_row(PREFIX, "aa:bb:cc:dd:ee:09", watched1="orig")

        # Simulate two successive plugin-run cycles with the same matching event.
        process_plugin_events(db, plugin, [event])
        process_plugin_events(db, plugin, [event])

        after_count = len(plugin_objects_rows(conn, PREFIX))
        assert after_count == before_count, (
            f"expected the duplicate 'new' row to be updated in place across cycles, not "
            f"re-inserted as a fresh row each time - started at {before_count} rows, now {after_count}"
        )

    def test_stale_duplicate_frozen_at_a_reportable_status_does_not_spam_events(self, plugin_db, monkeypatch):
        """The row-count fix above stops the duplicate from being re-INSERTed into
        Plugins_Objects, but says nothing about Plugins_Events: object_index_by_hash
        still never looks the orphaned duplicate up, so its status is never
        reconciled away from whatever it was frozen at. events_to_insert.append() is
        unconditional on `plugObj.status in statuses_to_report_on` - unlike
        history_to_insert, which is correctly gated on changed_this_cycle - so a
        duplicate frozen at a reportable status (e.g. the real-world REPORT_ON
        default, ["new"]) generates a fresh Plugins_Events row, and therefore a
        fresh user notification (notification_sections.py's "plugins" section reads
        this table directly), on every single cycle it remains unreconciled."""
        db, conn = plugin_db
        cur = conn.cursor()
        seed_plugin_object(cur, PREFIX, "aa:bb:cc:dd:ee:10", status="new", watched1="orig")
        seed_plugin_object(cur, PREFIX, "aa:bb:cc:dd:ee:10", status="watched-not-changed", watched1="orig")
        conn.commit()

        def _report_on_new(key, default=""):
            if key.endswith("_REPORT_ON"):
                return ["new"]
            return default

        monkeypatch.setattr("plugin.get_setting_value", _report_on_new)

        plugin = make_plugin_dict(PREFIX)
        event = make_plugin_event_row(PREFIX, "aa:bb:cc:dd:ee:10", watched1="orig")

        process_plugin_events(db, plugin, [event])
        process_plugin_events(db, plugin, [event])

        events = plugin_events_rows(conn, PREFIX)
        assert len(events) <= 1, (
            "the stale duplicate's frozen 'new' status must be reported at most once, "
            f"not every cycle it remains unreconciled - got {len(events)} Plugins_Events "
            "rows after 2 cycles"
        )
