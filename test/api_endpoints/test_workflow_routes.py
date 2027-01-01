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

import pytest

import api_server.api_server_start as api_server_start
import conf
from helper import get_setting_value


@pytest.fixture(scope="session")
def api_token():
    return get_setting_value("API_TOKEN")


@pytest.fixture
def client():
    with api_server_start.app.test_client() as client:
        yield client


def auth_headers(token):
    return {"Authorization": f"Bearer {token}"}


class FakeWorkflowManager:
    """Stands in for the real WorkflowManager - validate_workflow_tokens()
    here mirrors the real rule (every {{trigger.X}} token must name a
    column in a small allowlist), but never touches a real DB or file."""

    VALID_COLUMNS = {"devName", "devMac"}

    def __init__(self, workflows):
        self.workflows = workflows

    def validate_workflow_tokens(self, workflow):
        token_re = re.compile(r"\{\{trigger\.(\w+)\}\}")

        def _scan(node):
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
    monkeypatch.setattr(conf, "workflow_manager_instance", None, raising=False)
    resp = client.get("/config/workflows/export", headers=auth_headers(api_token))
    assert resp.status_code == 503


def test_export_rejects_an_unauthenticated_request(client, fake_manager):
    resp = client.get("/config/workflows/export")
    assert resp.status_code in (401, 403)


def test_import_accepts_an_empty_list(client, api_token, fake_manager):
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
    manager, tmp_path = fake_manager
    client.post(
        "/config/workflows/import",
        json={"content": base64.b64encode(b"[]").decode()},
        headers={**auth_headers(api_token), "Content-Type": "application/json"},
    )
    assert os.listdir(tmp_path) == ["workflows.json"]


def test_import_failed_replace_leaves_file_and_memory_intact(client, api_token, fake_manager, monkeypatch):
    manager, tmp_path = fake_manager
    original_on_disk = (tmp_path / "workflows.json").read_text()

    def _boom(*args, **kwargs):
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


def test_import_rejects_an_unauthenticated_request(client, fake_manager):
    resp = client.post(
        "/config/workflows/import",
        json={"content": base64.b64encode(b"[]").decode()},
        content_type="application/json",
    )
    assert resp.status_code in (401, 403)
