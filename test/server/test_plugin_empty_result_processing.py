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

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from db_test_helpers import (  # noqa: E402
    make_plugin_db,
    make_plugin_dict,
    make_plugin_event_row,
    seed_plugin_object,
    plugin_objects_rows,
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
