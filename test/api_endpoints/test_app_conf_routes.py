"""Route-level tests for /config/app-conf/export and /config/app-conf/import -
these verify the Flask route's own request/response plumbing (base64
decode, multipart fallback, error-to-HTTP-code mapping, auth requirement)
against a monkeypatched export_app_conf()/restore_app_conf(), never the
real live app.conf - that validation logic has its own dedicated, isolated
unit tests in test/server/test_app_conf_restore.py.
"""

import base64
import io

import pytest

import api_server.api_server_start as api_server_start
from app_conf_restore import AppConfRestoreError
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


def test_export_returns_the_app_conf_bytes_with_download_headers(client, api_token, monkeypatch):
    """The export route returns export_app_conf()'s bytes unchanged, with
    an attachment Content-Disposition naming app.conf."""
    monkeypatch.setattr(api_server_start, "export_app_conf", lambda: b"TIMEZONE='UTC'\n")

    resp = client.get("/config/app-conf/export", headers=auth_headers(api_token))

    assert resp.status_code == 200
    assert resp.data == b"TIMEZONE='UTC'\n"
    assert "attachment" in resp.headers.get("Content-Disposition", "")
    assert "app.conf" in resp.headers.get("Content-Disposition", "")


def test_export_rejects_an_unauthenticated_request(client):
    """The export route enforces auth_callable=is_authorized like every
    other route, not just the import side."""
    resp = client.get("/config/app-conf/export")
    assert resp.status_code in (401, 403)


def test_import_decodes_base64_json_content_and_calls_restore(client, api_token, monkeypatch):
    """A JSON body's base64-encoded `content` field is decoded and passed
    to restore_app_conf() as plain text, unchanged."""
    received = []
    monkeypatch.setattr(api_server_start, "restore_app_conf", lambda text: received.append(text))

    payload_text = "TIMEZONE='UTC'\nA=1\n"
    resp = client.post(
        "/config/app-conf/import",
        json={"content": base64.b64encode(payload_text.encode()).decode()},
        headers={**auth_headers(api_token), "Content-Type": "application/json"},
    )

    assert resp.status_code == 200
    assert resp.json.get("success") is True
    assert received == [payload_text]


def test_import_accepts_a_multipart_file_upload(client, api_token, monkeypatch):
    """A multipart `file` field is read and decoded as plain text, the
    same as the base64-JSON path, when no JSON body is sent instead."""
    received = []
    monkeypatch.setattr(api_server_start, "restore_app_conf", lambda text: received.append(text))

    payload_text = "TIMEZONE='UTC'\n"
    resp = client.post(
        "/config/app-conf/import",
        data={"file": (io.BytesIO(payload_text.encode()), "app.conf")},
        headers=auth_headers(api_token),
        content_type="multipart/form-data",
    )

    assert resp.status_code == 200
    assert resp.json.get("success") is True
    assert received == [payload_text]


def test_import_rejects_invalid_base64(client, api_token):
    """Malformed base64 in `content` is rejected with a clean 400, not an
    uncaught decode exception."""
    resp = client.post(
        "/config/app-conf/import",
        json={"content": "not valid base64!!"},
        headers={**auth_headers(api_token), "Content-Type": "application/json"},
    )
    assert resp.status_code == 400
    assert resp.json.get("success") is False


def test_import_rejects_missing_content(client, api_token):
    """A request with neither a JSON `content` field nor a multipart
    `file` field is rejected with a clean 400."""
    resp = client.post(
        "/config/app-conf/import",
        headers=auth_headers(api_token),
        content_type="multipart/form-data",
    )
    assert resp.status_code == 400
    assert resp.json.get("success") is False


def test_import_rejects_a_non_object_json_body_cleanly(client, api_token):
    """A JSON body that isn't an object (e.g. a bare list) has no .get()
    method - must be rejected with a clean 400, not an uncaught
    AttributeError surfacing as a 500."""
    resp = client.post(
        "/config/app-conf/import",
        json=[],
        headers={**auth_headers(api_token), "Content-Type": "application/json"},
    )
    assert resp.status_code == 400
    assert resp.json.get("success") is False


def test_import_rejects_a_non_string_content_field_cleanly(client, api_token):
    """A `content` field that isn't a string (e.g. an int) would otherwise
    reach base64.b64decode() and raise an uncaught TypeError, surfacing as
    a 500 instead of a clean 400."""
    resp = client.post(
        "/config/app-conf/import",
        json={"content": 1},
        headers={**auth_headers(api_token), "Content-Type": "application/json"},
    )
    assert resp.status_code == 400
    assert resp.json.get("success") is False


def test_import_surfaces_a_validation_rejection_as_400(client, api_token, monkeypatch):
    """An AppConfRestoreError raised by restore_app_conf() becomes a 400
    response naming the same problem, not a 500."""
    def _reject(text):
        """Stand in for restore_app_conf(), always rejecting."""
        raise AppConfRestoreError("SOME_KEY is not a registered setting")

    monkeypatch.setattr(api_server_start, "restore_app_conf", _reject)

    resp = client.post(
        "/config/app-conf/import",
        json={"content": base64.b64encode(b"SOME_KEY='x'\n").decode()},
        headers={**auth_headers(api_token), "Content-Type": "application/json"},
    )

    assert resp.status_code == 400
    assert resp.json.get("success") is False
    assert "SOME_KEY is not a registered setting" in resp.json.get("error", "")


def test_import_rejects_an_unauthenticated_request(client):
    """The import route enforces auth_callable=is_authorized like every
    other route."""
    resp = client.post(
        "/config/app-conf/import",
        json={"content": base64.b64encode(b"A=1\n").decode()},
        content_type="application/json",
    )
    assert resp.status_code in (401, 403)
