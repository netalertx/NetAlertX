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
from helper import AppConfRestoreError, get_setting_value


@pytest.fixture(scope="session")
def api_token():
    return get_setting_value("API_TOKEN")


@pytest.fixture
def client():
    with api_server_start.app.test_client() as client:
        yield client


def auth_headers(token):
    return {"Authorization": f"Bearer {token}"}


def test_export_returns_the_app_conf_bytes_with_download_headers(client, api_token, monkeypatch):
    monkeypatch.setattr(api_server_start, "export_app_conf", lambda: b"TIMEZONE='UTC'\n")

    resp = client.get("/config/app-conf/export", headers=auth_headers(api_token))

    assert resp.status_code == 200
    assert resp.data == b"TIMEZONE='UTC'\n"
    assert "attachment" in resp.headers.get("Content-Disposition", "")
    assert "app.conf" in resp.headers.get("Content-Disposition", "")


def test_export_rejects_an_unauthenticated_request(client):
    resp = client.get("/config/app-conf/export")
    assert resp.status_code in (401, 403)


def test_import_decodes_base64_json_content_and_calls_restore(client, api_token, monkeypatch):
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
    resp = client.post(
        "/config/app-conf/import",
        json={"content": "not valid base64!!"},
        headers={**auth_headers(api_token), "Content-Type": "application/json"},
    )
    assert resp.status_code == 400
    assert resp.json.get("success") is False


def test_import_rejects_missing_content(client, api_token):
    resp = client.post(
        "/config/app-conf/import",
        headers=auth_headers(api_token),
        content_type="multipart/form-data",
    )
    assert resp.status_code == 400
    assert resp.json.get("success") is False


def test_import_surfaces_a_validation_rejection_as_400(client, api_token, monkeypatch):
    def _reject(text):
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
    resp = client.post(
        "/config/app-conf/import",
        json={"content": base64.b64encode(b"A=1\n").decode()},
        content_type="application/json",
    )
    assert resp.status_code in (401, 403)
