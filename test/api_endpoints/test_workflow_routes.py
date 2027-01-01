"""Route-level tests for /config/workflows/export and /config/workflows/import -
verify the Flask route's own request/response plumbing and
validation-before-mutation guarantee against a fake WorkflowManager
(conf.workflow_manager_instance), never the real live workflows.json.
"""

import base64
import io
import json
import os
import re
import stat
import threading
import time

import pytest

import api_server.api_server_start as api_server_start
import conf
from helper import get_setting_value


@pytest.fixture(scope="session")
def api_token():
    """The real, running backend's own API_TOKEN, for building the
    Authorization header every authenticated request in this file needs."""
    return get_setting_value("API_TOKEN")


@pytest.fixture
def client():
    """A Flask test client bound to the real app object, so route
    decorators (validate_request, auth_callable) run exactly as they
    would for a real request."""
    with api_server_start.app.test_client() as client:
        yield client


def auth_headers(token):
    """Build the Authorization header every authenticated request below needs."""
    return {"Authorization": f"Bearer {token}"}


class FakeWorkflowManager:
    """Stands in for the real WorkflowManager - validate_workflow_tokens()
    here mirrors the real rule (every {{trigger.X}} token must name a
    column in a small allowlist), but never touches a real DB or file."""

    VALID_COLUMNS = {"devName", "devMac"}

    def __init__(self, workflows):
        self.workflows = workflows

    def validate_workflow_tokens(self, workflow):
        """Mirror the real rule: every {{trigger.X}} token in `workflow`
        must name a column in VALID_COLUMNS."""
        token_re = re.compile(r"\{\{trigger\.(\w+)\}\}")

        def _scan(node):
            """Recursively check every string leaf under `node`."""
            if isinstance(node, str):
                return all(col in self.VALID_COLUMNS for col in token_re.findall(node))
            if isinstance(node, dict):
                return all(_scan(v) for v in node.values())
            if isinstance(node, list):
                return all(_scan(item) for item in node)
            return True

        return _scan(workflow)


@pytest.fixture
def fake_manager(monkeypatch, tmp_path):
    """Install a FakeWorkflowManager as conf.workflow_manager_instance and
    point fullConfFolder at a scratch dir with a seed workflows.json, so
    every test below exercises the real route against fake, isolated state."""
    manager = FakeWorkflowManager([{"name": "existing", "trigger": {}}])
    monkeypatch.setattr(conf, "workflow_manager_instance", manager, raising=False)
    monkeypatch.setattr(api_server_start, "fullConfFolder", str(tmp_path))
    (tmp_path / "workflows.json").write_text("[]")
    return manager, tmp_path


def test_export_returns_the_current_workflows(client, api_token, fake_manager):
    """The downloaded content is the bare list /config/workflows/import
    itself expects as its own top-level value, not wrapped in an envelope -
    a download-then-reimport of this exact response must round-trip."""
    resp = client.get("/config/workflows/export", headers=auth_headers(api_token))
    assert resp.status_code == 200
    assert json.loads(resp.data) == [{"name": "existing", "trigger": {}}]
    assert "attachment" in resp.headers.get("Content-Disposition", "")
    assert "workflows.json" in resp.headers.get("Content-Disposition", "")


def test_export_then_import_round_trips(client, api_token, fake_manager):
    """What export returns is directly re-importable without modification."""
    export_resp = client.get("/config/workflows/export", headers=auth_headers(api_token))
    exported_bytes = export_resp.data

    import_resp = client.post(
        "/config/workflows/import",
        json={"content": base64.b64encode(exported_bytes).decode()},
        headers={**auth_headers(api_token), "Content-Type": "application/json"},
    )
    assert import_resp.status_code == 200
    assert import_resp.json.get("success") is True


def test_export_returns_503_when_manager_not_ready(client, api_token, monkeypatch):
    """The export route can't return anything meaningful before
    conf.workflow_manager_instance is set - it returns 503, not a crash."""
    monkeypatch.setattr(conf, "workflow_manager_instance", None, raising=False)
    resp = client.get("/config/workflows/export", headers=auth_headers(api_token))
    assert resp.status_code == 503
    assert resp.json.get("success") is False


def test_export_rejects_an_unauthenticated_request(client, fake_manager):
    """The export route enforces auth_callable=is_authorized like every
    other route."""
    resp = client.get("/config/workflows/export")
    assert resp.status_code in (401, 403)


def test_import_rejects_a_non_object_json_body_cleanly(client, api_token, fake_manager):
    """A JSON body that isn't an object (e.g. a bare list) has no .get()
    method - must be rejected with a clean 400, not an uncaught
    AttributeError surfacing as a 500."""
    resp = client.post(
        "/config/workflows/import",
        json=[],
        headers={**auth_headers(api_token), "Content-Type": "application/json"},
    )
    assert resp.status_code == 400
    assert resp.json.get("success") is False


def test_import_rejects_a_non_string_content_field_cleanly(client, api_token, fake_manager):
    """A `content` field that isn't a string (e.g. an int) would otherwise
    reach base64.b64decode() and raise an uncaught TypeError, surfacing as
    a 500 instead of a clean 400."""
    resp = client.post(
        "/config/workflows/import",
        json={"content": 1},
        headers={**auth_headers(api_token), "Content-Type": "application/json"},
    )
    assert resp.status_code == 400
    assert resp.json.get("success") is False


def test_import_rejects_a_non_string_enabled_value(client, api_token, fake_manager):
    """A JSON boolean `enabled` value (valid JSON, but not the string
    "Yes"/"No" process_event() expects) must be rejected at import time -
    process_event()'s own `.lower()` call raises AttributeError on a bool,
    which would otherwise crash the main loop on this workflow's very next
    event, not just at the next restart."""
    manager, tmp_path = fake_manager
    original_on_disk = (tmp_path / "workflows.json").read_text()
    bad_workflow = [{"name": "uploaded", "enabled": True, "trigger": {}}]
    resp = client.post(
        "/config/workflows/import",
        json={"content": base64.b64encode(json.dumps(bad_workflow).encode()).decode()},
        headers={**auth_headers(api_token), "Content-Type": "application/json"},
    )
    assert resp.status_code == 400
    assert "enabled" in resp.json.get("error", "")
    assert manager.workflows == [{"name": "existing", "trigger": {}}]
    assert (tmp_path / "workflows.json").read_text() == original_on_disk


def test_import_rejects_an_enabled_workflow_missing_execution_fields(client, api_token, fake_manager):
    """A workflow with enabled="Yes" but no "actions"/"conditions" would
    KeyError inside execute_workflow()/execute_actions() the moment its
    trigger actually fires - rejected at import time instead."""
    manager, tmp_path = fake_manager
    original_on_disk = (tmp_path / "workflows.json").read_text()
    bad_workflow = [{"name": "uploaded", "enabled": "Yes", "trigger": {}}]
    resp = client.post(
        "/config/workflows/import",
        json={"content": base64.b64encode(json.dumps(bad_workflow).encode()).decode()},
        headers={**auth_headers(api_token), "Content-Type": "application/json"},
    )
    assert resp.status_code == 400
    assert manager.workflows == [{"name": "existing", "trigger": {}}]
    assert (tmp_path / "workflows.json").read_text() == original_on_disk


def test_import_rejects_an_enabled_workflow_with_a_malformed_trigger(client, api_token, fake_manager):
    """A workflow with enabled="Yes", a real "conditions"/"actions" list,
    but a trigger missing "object_type"/"event_type" (or not an object at
    all) passes every existing shape check yet still KeyErrors inside
    Trigger.__init__ (server/workflows/triggers.py) the moment process_event()
    constructs it for this workflow on the very next event - rejected at
    import time instead, for each malformed shape."""
    manager, tmp_path = fake_manager
    original_on_disk = (tmp_path / "workflows.json").read_text()
    for bad_trigger in ({}, {"object_type": "Devices"}, {"event_type": "insert"}, "Devices", []):
        bad_workflow = [{
            "name": "uploaded",
            "enabled": "Yes",
            "trigger": bad_trigger,
            "conditions": [],
            "actions": [],
        }]
        resp = client.post(
            "/config/workflows/import",
            json={"content": base64.b64encode(json.dumps(bad_workflow).encode()).decode()},
            headers={**auth_headers(api_token), "Content-Type": "application/json"},
        )
        assert resp.status_code == 400, bad_trigger
        assert "trigger" in resp.json.get("error", ""), bad_trigger
        assert manager.workflows == [{"name": "existing", "trigger": {}}]
        assert (tmp_path / "workflows.json").read_text() == original_on_disk


def test_import_accepts_an_enabled_workflow_with_a_well_formed_trigger(client, api_token, fake_manager):
    """The positive case for the malformed-trigger check above - a real,
    well-formed trigger object must still be accepted."""
    manager, tmp_path = fake_manager
    good_workflow = [{
        "name": "uploaded",
        "enabled": "Yes",
        "trigger": {"object_type": "Devices", "event_type": "insert"},
        "conditions": [],
        "actions": [],
    }]
    resp = client.post(
        "/config/workflows/import",
        json={"content": base64.b64encode(json.dumps(good_workflow).encode()).decode()},
        headers={**auth_headers(api_token), "Content-Type": "application/json"},
    )
    assert resp.status_code == 200
    assert manager.workflows == good_workflow


def test_import_accepts_a_disabled_workflow_with_no_execution_fields(client, api_token, fake_manager):
    """A disabled (or default-disabled, no "enabled" key at all) workflow
    never reaches process_event()'s enabled branch, so it legitimately
    needs none of the execution-only fields - must still be accepted,
    matching the pre-existing empty-object case this check must not
    regress."""
    manager, tmp_path = fake_manager
    resp = client.post(
        "/config/workflows/import",
        json={"content": base64.b64encode(b'[{"name": "off", "enabled": "No"}]').decode()},
        headers={**auth_headers(api_token), "Content-Type": "application/json"},
    )
    assert resp.status_code == 200
    assert manager.workflows == [{"name": "off", "enabled": "No"}]


def test_import_accepts_an_empty_list(client, api_token, fake_manager):
    """An empty list is a legitimate "no workflows configured" state, not
    malformed input - it must be accepted and published."""
    manager, tmp_path = fake_manager
    resp = client.post(
        "/config/workflows/import",
        json={"content": base64.b64encode(b"[]").decode()},
        headers={**auth_headers(api_token), "Content-Type": "application/json"},
    )
    assert resp.status_code == 200
    assert resp.json.get("success") is True
    assert resp.json.get("workflows") == 0
    assert manager.workflows == []
    assert (tmp_path / "workflows.json").read_text() == "[]"


def test_import_rejects_a_non_list_top_level_value(client, api_token, fake_manager):
    """A JSON object (not a list) at the top level is rejected outright,
    leaving the file and in-memory state untouched."""
    manager, tmp_path = fake_manager
    original_on_disk = (tmp_path / "workflows.json").read_text()
    resp = client.post(
        "/config/workflows/import",
        json={"content": base64.b64encode(b'{"not": "a list"}').decode()},
        headers={**auth_headers(api_token), "Content-Type": "application/json"},
    )
    assert resp.status_code == 400
    assert resp.json.get("success") is False
    assert manager.workflows == [{"name": "existing", "trigger": {}}]
    assert (tmp_path / "workflows.json").read_text() == original_on_disk


def test_import_rejects_a_non_object_entry(client, api_token, fake_manager):
    """A non-object list entry is rejected outright, naming its index,
    leaving the file and in-memory state untouched."""
    manager, tmp_path = fake_manager
    original_on_disk = (tmp_path / "workflows.json").read_text()
    resp = client.post(
        "/config/workflows/import",
        json={"content": base64.b64encode(b'["not an object"]').decode()},
        headers={**auth_headers(api_token), "Content-Type": "application/json"},
    )
    assert resp.status_code == 400
    assert "Entry 0" in resp.json.get("error", "")
    assert manager.workflows == [{"name": "existing", "trigger": {}}]
    assert (tmp_path / "workflows.json").read_text() == original_on_disk


def test_import_rejects_an_entry_with_an_invalid_trigger_token(client, api_token, fake_manager):
    """An entry whose {{trigger.X}} token names a column outside
    VALID_COLUMNS is rejected outright, leaving the file and in-memory
    state untouched."""
    manager, tmp_path = fake_manager
    original_on_disk = (tmp_path / "workflows.json").read_text()
    bad_workflow = [{"name": "bad", "trigger": "{{trigger.notAColumn}}"}]
    resp = client.post(
        "/config/workflows/import",
        json={"content": base64.b64encode(json.dumps(bad_workflow).encode()).decode()},
        headers={**auth_headers(api_token), "Content-Type": "application/json"},
    )
    assert resp.status_code == 400
    assert manager.workflows == [{"name": "existing", "trigger": {}}]
    assert (tmp_path / "workflows.json").read_text() == original_on_disk


def test_import_rejects_an_empty_object_entry_with_an_invalid_token_only(client, api_token, fake_manager):
    """An empty object ({}) has no tokens at all, so it's actually valid
    (vacuously true) - this asserts that explicitly, rather than assuming
    it behaves like the non-object-entry rejection above."""
    manager, tmp_path = fake_manager
    resp = client.post(
        "/config/workflows/import",
        json={"content": base64.b64encode(b"[{}]").decode()},
        headers={**auth_headers(api_token), "Content-Type": "application/json"},
    )
    assert resp.status_code == 200
    assert manager.workflows == [{}]


def test_import_validates_the_complete_document_before_any_mutation(client, api_token, fake_manager):
    """Entry 0 is valid, entry 1 is not - neither the file nor
    manager.workflows may be touched."""
    manager, tmp_path = fake_manager
    original_on_disk = (tmp_path / "workflows.json").read_text()
    payload = [
        {"name": "good", "trigger": "{{trigger.devName}}"},
        {"name": "bad", "trigger": "{{trigger.notAColumn}}"},
    ]
    resp = client.post(
        "/config/workflows/import",
        json={"content": base64.b64encode(json.dumps(payload).encode()).decode()},
        headers={**auth_headers(api_token), "Content-Type": "application/json"},
    )
    assert resp.status_code == 400
    assert manager.workflows == [{"name": "existing", "trigger": {}}]
    assert (tmp_path / "workflows.json").read_text() == original_on_disk


def test_import_accepts_a_multipart_file_upload(client, api_token, fake_manager):
    """A multipart `file` field is accepted the same as the base64-JSON
    path, when no JSON body is sent instead."""
    manager, tmp_path = fake_manager
    resp = client.post(
        "/config/workflows/import",
        data={"file": (io.BytesIO(b'[{"name": "uploaded"}]'), "workflows.json")},
        headers=auth_headers(api_token),
        content_type="multipart/form-data",
    )
    assert resp.status_code == 200
    assert manager.workflows == [{"name": "uploaded"}]


def test_import_writes_atomically_no_orphan_temp_file_on_success(client, api_token, fake_manager):
    """A successful import leaves only the final workflows.json behind -
    no leftover temp file from write_file_atomically()."""
    manager, tmp_path = fake_manager
    client.post(
        "/config/workflows/import",
        json={"content": base64.b64encode(b"[]").decode()},
        headers={**auth_headers(api_token), "Content-Type": "application/json"},
    )
    assert os.listdir(tmp_path) == ["workflows.json"]


def test_import_failed_replace_leaves_file_and_memory_intact(client, api_token, fake_manager, monkeypatch):
    """A failed os.replace() (simulated "disk full") after validation has
    already passed must leave both the on-disk file and
    manager.workflows unchanged - the publish never actually happened."""
    manager, tmp_path = fake_manager
    original_on_disk = (tmp_path / "workflows.json").read_text()

    def _boom(*args, **kwargs):
        """Simulate a write failure at the os.replace() step."""
        raise OSError("disk full")

    monkeypatch.setattr(os, "replace", _boom)

    resp = client.post(
        "/config/workflows/import",
        json={"content": base64.b64encode(b"[]").decode()},
        headers={**auth_headers(api_token), "Content-Type": "application/json"},
    )
    assert resp.status_code == 500
    assert manager.workflows == [{"name": "existing", "trigger": {}}]
    assert (tmp_path / "workflows.json").read_text() == original_on_disk


def test_import_reconciles_manager_after_a_publish_that_syncs_but_not_durably(client, api_token, fake_manager, monkeypatch):
    """A directory-fsync failure happens strictly after os.replace() - the
    file already holds the new content by then, unlike every other
    failure mode (which leaves both the file and manager.workflows
    untouched, see test_import_failed_replace_leaves_file_and_memory_intact
    above). manager.workflows must be reconciled to match the file that's
    really there, with the durability problem still surfaced as a
    failure, not silently treated as an ordinary success."""
    manager, tmp_path = fake_manager

    real_fsync = os.fsync

    def _fsync_dir_only(fd):
        """Let the temp file's own fsync succeed; only fail the
        directory's fsync (the one opened via os.open(), not a regular
        file object)."""
        if isinstance(fd, int) and stat.S_ISDIR(os.fstat(fd).st_mode):
            raise OSError("directory fsync failed")
        return real_fsync(fd)

    monkeypatch.setattr(os, "fsync", _fsync_dir_only)

    new_workflows = [{"name": "uploaded", "trigger": {}}]
    resp = client.post(
        "/config/workflows/import",
        json={"content": base64.b64encode(json.dumps(new_workflows).encode()).decode()},
        headers={**auth_headers(api_token), "Content-Type": "application/json"},
    )

    assert resp.status_code == 500
    assert resp.json.get("success") is False
    assert manager.workflows == new_workflows
    assert json.loads((tmp_path / "workflows.json").read_text()) == new_workflows


def test_import_rejects_an_unauthenticated_request(client, fake_manager):
    """The import route enforces auth_callable=is_authorized like every
    other route."""
    resp = client.post(
        "/config/workflows/import",
        json={"content": base64.b64encode(b"[]").decode()},
        content_type="application/json",
    )
    assert resp.status_code in (401, 403)


def test_import_serializes_concurrent_requests_file_and_memory_never_disagree(api_token, fake_manager, monkeypatch):
    """Two overlapping /config/workflows/import requests must never leave
    the file holding one request's content while manager.workflows holds
    the other's - without a lock around both the write and the assignment,
    request A could write, then request B could write and assign, then A's
    own (now-delayed) assignment could run last, leaving memory holding A
    while the file holds B. A short, deliberate delay is injected between
    the write and the assignment for every request, on both threads, to
    maximize the chance of exposing exactly that interleaving if the lock
    weren't there; the test itself does not pick a winner - it only checks
    that whichever content ends up in the file is the same one `
    manager.workflows` ends up holding.
    """
    manager, tmp_path = fake_manager
    real_write = api_server_start.write_file_atomically

    def _delayed_write(path, content, mode=None):
        """Wrap the real write_file_atomically() with a short delay
        afterward, widening the window a missing lock would need to
        actually interleave two requests' write+assign pairs."""
        real_write(path, content, mode=mode)
        time.sleep(0.05)

    monkeypatch.setattr(api_server_start, "write_file_atomically", _delayed_write)

    payloads = {
        "A": json.dumps([{"name": "from-A"}]),
        "B": json.dumps([{"name": "from-B"}]),
    }
    results = {}

    def _post(label):
        """POST payloads[label]'s content on its own test client, recording
        the response status in results[label]."""
        with api_server_start.app.test_client() as thread_client:
            resp = thread_client.post(
                "/config/workflows/import",
                json={"content": base64.b64encode(payloads[label].encode()).decode()},
                headers={**auth_headers(api_token), "Content-Type": "application/json"},
            )
            results[label] = resp.status_code

    threads = [threading.Thread(target=_post, args=(label,)) for label in ("A", "B")]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert results == {"A": 200, "B": 200}
    on_disk = json.loads((tmp_path / "workflows.json").read_text())
    assert on_disk == manager.workflows, "file and in-memory workflows disagree after concurrent imports"
