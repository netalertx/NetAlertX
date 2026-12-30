import io
import json
import threading
from unittest.mock import patch
from urllib.parse import urlparse

import pytest
from werkzeug.test import EnvironBuilder
from werkzeug.wrappers import Request

from api_server import mcp_endpoint, cors_utils
from api_server.api_server_start import app
from helper import get_setting_value


@pytest.fixture(scope="module")
def api_token():
    """Provide a synthetic API_TOKEN scoped to this module so tests never rely on installed config."""
    synthetic_token = "synthetic_mcp_test_token_12345"

    def _get_setting(key, *args, **kwargs):
        """Return the synthetic token/port for API_TOKEN/GRAPHQL_PORT, else delegate to the real get_setting_value()."""
        if key == "API_TOKEN":
            return synthetic_token
        if key == "GRAPHQL_PORT":
            return "20212"
        return get_setting_value(key, *args, **kwargs)

    with patch("api_server.mcp_endpoint.get_setting_value", side_effect=_get_setting), \
         patch("api_server.api_server_start.get_setting_value", side_effect=_get_setting):
        yield synthetic_token


@pytest.fixture(autouse=True)
def clear_mcp_sessions():
    """Ensure MCP session state is clean before and after every test."""
    with mcp_endpoint._sessions_lock:
        mcp_endpoint._mcp_sessions.clear()
    yield
    with mcp_endpoint._sessions_lock:
        mcp_endpoint._mcp_sessions.clear()


@pytest.fixture
def client():
    """Yield a Flask test client for the API server."""
    with app.test_client() as client:
        yield client


def auth_headers(api_token, **extra):
    headers = {"Authorization": f"Bearer {api_token}"}
    headers.update(extra)
    return headers


def init_params(version="2025-03-26"):
    """Build a valid MCP initialize params payload for the requested protocol version."""
    return {
        "protocolVersion": version,
        "capabilities": {},
        "clientInfo": {"name": "pytest", "version": "1.0.0"},
    }


def _index_batch_by_id(replies):
    """Index JSON-RPC batch replies by ID after asserting no boolean IDs are masquerading as ints."""
    indexed = {}
    for item in replies:
        rid = item.get("id")
        assert rid is None or type(rid) in (int, str), f"Unexpected JSON-RPC reply ID type: {type(rid).__name__}"
        indexed[rid] = item
    return indexed


@pytest.mark.parametrize("legacy_path, method", [
    ("/mcp/sse", "GET"),
    ("/mcp/sse", "POST"),
    ("/mcp/messages", "POST"),
    ("/sse", "GET"),
    ("/sse", "POST"),
])
def test_legacy_sse_endpoints_removed(client, api_token, legacy_path, method):
    """Legacy SSE endpoints (/mcp/sse, /mcp/messages, /sse) are removed and return 404."""
    req_fn = getattr(client, method.lower())
    resp = req_fn(legacy_path, headers=auth_headers(api_token))
    assert resp.status_code == 404


# =============================================================================
# STREAMABLE HTTP (/mcp) TESTS
# =============================================================================

@pytest.mark.parametrize("client_version, expected_version", [
    ("2025-03-26", "2025-03-26"),
    ("2025-06-18", "2025-06-18"),
    ("2024-11-05", "2024-11-05"),
    ("2099-01-01", "2025-06-18"),
])
def test_mcp_streamable_http_initialize_version_negotiation(client, api_token, client_version, expected_version):
    """POST /mcp initialize negotiates protocolVersion and issues Mcp-Session-Id header."""
    payload = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "initialize",
        "params": {
            "protocolVersion": client_version,
            "capabilities": {},
            "clientInfo": {"name": "pytest-client", "version": "1.0.0"}
        }
    }
    resp = client.post("/mcp", json=payload, headers=auth_headers(api_token))
    assert resp.status_code == 200
    session_id = resp.headers.get("Mcp-Session-Id")
    assert session_id is not None
    assert mcp_endpoint.is_valid_session_id(session_id)
    assert resp.headers.get("MCP-Protocol-Version") == expected_version

    body = resp.get_json()
    assert body["jsonrpc"] == "2.0"
    assert type(body["id"]) is int and body["id"] == 1
    assert body["result"]["protocolVersion"] == expected_version
    assert body["result"]["serverInfo"]["name"] == "NetAlertX"


def test_mcp_streamable_http_initialize_rejects_preset_session_id(client, api_token):
    """POST /mcp initialize must reject a client-supplied Mcp-Session-Id (404 for unknown/terminated, 400 for live)."""
    preset_id = "a" * 32
    payload = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "initialize",
        "params": init_params("2025-03-26")
    }
    resp = client.post(
        "/mcp",
        json=payload,
        headers=auth_headers(api_token, **{"Mcp-Session-Id": preset_id})
    )
    assert resp.status_code == 404
    body = resp.get_json()
    assert body["error"]["code"] == -32001
    assert mcp_endpoint.get_session(preset_id) is None


def test_mcp_streamable_http_rejects_unsupported_protocol_header(client, api_token):
    """Requests with an unsupported MCP-Protocol-Version header must return 400."""
    payload = {"jsonrpc": "2.0", "id": 1, "method": "ping"}
    resp = client.post(
        "/mcp",
        json=payload,
        headers=auth_headers(api_token, **{"MCP-Protocol-Version": "1999-01-01"})
    )
    assert resp.status_code == 400


def test_mcp_streamable_http_stateful_lifecycle(client, api_token):
    """Full stateful lifecycle: initialize -> notifications/initialized (202) -> ping -> DELETE /mcp (200) -> 404."""
    # 1. Initialize
    init_resp = client.post(
        "/mcp",
        json={"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": init_params("2025-03-26")},
        headers=auth_headers(api_token)
    )
    assert init_resp.status_code == 200
    session_id = init_resp.headers["Mcp-Session-Id"]

    # 2. Send notifications/initialized -> 202 Accepted with empty body
    notif_resp = client.post(
        "/mcp",
        json={"jsonrpc": "2.0", "method": "notifications/initialized"},
        headers=auth_headers(api_token, **{"Mcp-Session-Id": session_id})
    )
    assert notif_resp.status_code == 202
    assert notif_resp.get_data(as_text=True) == ""

    # 3. Stateful ping
    ping_resp = client.post(
        "/mcp",
        json={"jsonrpc": "2.0", "id": 2, "method": "ping"},
        headers=auth_headers(api_token, **{"Mcp-Session-Id": session_id})
    )
    assert ping_resp.status_code == 200
    assert ping_resp.get_json()["result"] == {}
    assert ping_resp.headers.get("Mcp-Session-Id") == session_id

    # 4. Terminate session via DELETE /mcp
    del_resp = client.delete(
        "/mcp",
        headers=auth_headers(api_token, **{"Mcp-Session-Id": session_id})
    )
    assert del_resp.status_code == 200
    assert del_resp.get_json()["status"] == "terminated"

    # 5. Subsequent DELETE or POST with terminated session_id returns 404
    del_again = client.delete(
        "/mcp",
        headers=auth_headers(api_token, **{"Mcp-Session-Id": session_id})
    )
    assert del_again.status_code == 404

    post_after_del = client.post(
        "/mcp",
        json={"jsonrpc": "2.0", "id": 3, "method": "ping"},
        headers=auth_headers(api_token, **{"Mcp-Session-Id": session_id})
    )
    assert post_after_del.status_code == 404


def test_mcp_streamable_http_session_id_validation(client, api_token):
    """Malformed Mcp-Session-Id returns 400; unknown valid-format Mcp-Session-Id returns 404."""
    # Malformed session ID
    bad_resp = client.post(
        "/mcp",
        json={"jsonrpc": "2.0", "id": 1, "method": "ping"},
        headers=auth_headers(api_token, **{"Mcp-Session-Id": "not-a-valid-hex-id!"})
    )
    assert bad_resp.status_code == 400

    # Unknown 32-char hex session ID
    unknown_resp = client.post(
        "/mcp",
        json={"jsonrpc": "2.0", "id": 1, "method": "ping"},
        headers=auth_headers(api_token, **{"Mcp-Session-Id": "0" * 32})
    )
    assert unknown_resp.status_code == 404

    # DELETE without Mcp-Session-Id header -> 400
    del_missing = client.delete("/mcp", headers=auth_headers(api_token))
    assert del_missing.status_code == 400


@pytest.mark.parametrize("method", ["tools/list", "resources/list", "prompts/list", "ping"])
def test_mcp_streamable_http_stateless_methods(client, api_token, method):
    """Stateless POST /mcp calls without Mcp-Session-Id succeed directly."""
    resp = client.post(
        "/mcp",
        json={"jsonrpc": "2.0", "id": 10, "method": method},
        headers=auth_headers(api_token)
    )
    assert resp.status_code == 200
    body = resp.get_json()
    assert body["jsonrpc"] == "2.0"
    assert type(body["id"]) is int and body["id"] == 10
    assert "error" not in body
    result = body["result"]
    assert isinstance(result, dict)
    if method == "ping":
        assert result == {}
    else:
        list_key = method.split("/", 1)[0]
        assert isinstance(result.get(list_key), list)


@patch("api_server.mcp_endpoint._execute_tool")
def test_mcp_streamable_http_stateless_tools_call(mock_exec, client, api_token):
    """Stateless POST /mcp tools/call executes the selected route with the supplied arguments."""
    expected_result = {"content": [{"type": "text", "text": "{\"ok\": true}"}], "isError": False}
    mock_exec.return_value = expected_result
    fake_route = {"path": "/devices/totals", "method": "GET", "operation_id": "get_device_totals"}
    supplied_args = {"period": "7 days"}
    with patch("api_server.mcp_endpoint.find_route_for_tool", return_value=fake_route) as mock_find:
        resp = client.post(
            "/mcp",
            json={
                "jsonrpc": "2.0",
                "id": 11,
                "method": "tools/call",
                "params": {"name": "get_device_totals", "arguments": supplied_args}
            },
            headers=auth_headers(api_token)
        )
    assert resp.status_code == 200
    mock_find.assert_called_once_with("get_device_totals")
    mock_exec.assert_called_once_with(fake_route, supplied_args)
    body = resp.get_json()
    assert body["result"] == expected_result


def test_mcp_streamable_http_jsonrpc_batching(client, api_token):
    """POST /mcp supports JSON-RPC batch arrays and enforces batch constraints."""
    # 1. Valid mixed batch (requests + notification)
    batch_payload = [
        {"jsonrpc": "2.0", "id": 1, "method": "ping"},
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "prompts/list"},
    ]
    resp = client.post("/mcp", json=batch_payload, headers=auth_headers(api_token))
    assert resp.status_code == 200
    results = resp.get_json()
    assert isinstance(results, list)
    assert len(results) == 2
    by_id = _index_batch_by_id(results)
    assert set(by_id.keys()) == {1, 2}
    assert by_id[1] == {"jsonrpc": "2.0", "id": 1, "result": {}}
    assert by_id[2]["jsonrpc"] == "2.0"
    assert "error" not in by_id[2]
    assert "prompts" in by_id[2]["result"]
    assert isinstance(by_id[2]["result"]["prompts"], list)

    # 2. Notifications-only batch -> 202
    notif_batch = [
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "method": "notifications/cancelled", "params": {"requestId": 1}},
    ]
    notif_resp = client.post("/mcp", json=notif_batch, headers=auth_headers(api_token))
    assert notif_resp.status_code == 202
    assert notif_resp.get_data(as_text=True) == ""

    # 3. Empty batch [] -> 400
    empty_resp = client.post("/mcp", json=[], headers=auth_headers(api_token))
    assert empty_resp.status_code == 400

    # 4. Oversized batch (> MAX_BATCH_SIZE) -> 400
    oversized = [{"jsonrpc": "2.0", "id": i, "method": "ping"} for i in range(mcp_endpoint.MAX_BATCH_SIZE + 1)]
    over_resp = client.post("/mcp", json=oversized, headers=auth_headers(api_token))
    assert over_resp.status_code == 400

    # 5. Batch containing initialize mixed with another request -> 400
    mixed_init = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": init_params("2025-03-26")},
        {"jsonrpc": "2.0", "id": 2, "method": "ping"},
    ]
    mixed_resp = client.post("/mcp", json=mixed_init, headers=auth_headers(api_token))
    assert mixed_resp.status_code == 400


def test_mcp_streamable_http_payload_size_limit(client, api_token):
    """POST /mcp payloads exceeding MAX_MCP_BODY_BYTES return 413 (both declared and chunked)."""
    oversized_body = json.dumps({
        "jsonrpc": "2.0",
        "id": 1,
        "method": "ping",
        "params": {"padding": "x" * (mcp_endpoint.MAX_MCP_BODY_BYTES + 1024)}
    })
    resp = client.post(
        "/mcp",
        data=oversized_body,
        content_type="application/json",
        headers=auth_headers(api_token)
    )
    assert resp.status_code == 413

    # Also exercise bounded stream reading when Content-Length is genuinely omitted (chunked/terminated stream)
    with patch.object(mcp_endpoint, "MAX_MCP_BODY_BYTES", 64):
        base = '{"jsonrpc":"2.0","id":1,"method":"ping","params":{"p":"'
        suffix = '"}}'
        exact_pad = "a" * (64 - len(base) - len(suffix))
        exact_bytes = (base + exact_pad + suffix).encode("utf-8")
        assert len(exact_bytes) == 64

        exact_stream = io.BytesIO(exact_bytes)
        exact_env = EnvironBuilder(
            path="/mcp",
            method="POST",
            headers=auth_headers(api_token),
            content_type="application/json",
            input_stream=exact_stream,
            environ_base={"wsgi.input_terminated": True},
        ).get_environ()
        exact_env.pop("CONTENT_LENGTH", None)
        exact_env.pop("HTTP_CONTENT_LENGTH", None)
        exact_resp = client.open(Request(exact_env))
        assert exact_resp.status_code == 200
        assert exact_stream.tell() == 64

        over_bytes = (base + exact_pad + ("b" * 64) + suffix).encode("utf-8")
        assert len(over_bytes) == 128
        over_stream = io.BytesIO(over_bytes)
        over_env = EnvironBuilder(
            path="/mcp",
            method="POST",
            headers=auth_headers(api_token),
            content_type="application/json",
            input_stream=over_stream,
            environ_base={"wsgi.input_terminated": True},
        ).get_environ()
        over_env.pop("CONTENT_LENGTH", None)
        over_env.pop("HTTP_CONTENT_LENGTH", None)
        over_resp = client.open(Request(over_env))
        assert over_resp.status_code == 413
        assert 0 < over_stream.tell() <= 65


def _normalize_sse_bytes(raw: bytes) -> bytes:
    """Normalize valid SSE line endings (CRLF, CR, LF) to LF without altering U+2028/U+2029."""
    return raw.replace(b"\r\n", b"\n").replace(b"\r", b"\n")


def _read_sse_frame(response_iter, max_chunks: int = 20) -> str:
    """Accumulate bounded SSE response chunks as raw bytes until the first blank-line frame delimiter."""
    buf = bytearray()
    for _ in range(max_chunks):
        chunk = next(response_iter)
        if isinstance(chunk, str):
            chunk = chunk.encode("utf-8")
        buf.extend(chunk)
        normalized = _normalize_sse_bytes(bytes(buf))
        if b"\n\n" in normalized:
            return normalized.split(b"\n\n", 1)[0].decode("utf-8")
    raise AssertionError(f"Incomplete SSE frame after {max_chunks} chunks: {bytes(buf)!r}")


def test_mcp_streamable_http_get_standalone_sse_stream(client, api_token):
    """GET /mcp streams queued JSON-RPC messages without emitting the legacy endpoint event."""
    # Create session via initialize with a pinned 2-slot queue capacity
    current_get_setting = mcp_endpoint.get_setting_value

    def _get_setting_with_queue_capacity(key, *args, **kwargs):
        """Return a 2-slot MCP queue capacity and delegate all other settings."""
        if key == "MCP_QUEUE_MAXSIZE":
            return "2"
        return current_get_setting(key, *args, **kwargs)

    with patch("api_server.mcp_endpoint.get_setting_value", side_effect=_get_setting_with_queue_capacity):
        init_resp = client.post(
            "/mcp",
            json={"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": init_params("2025-03-26")},
            headers=auth_headers(api_token)
        )
    session_id = init_resp.headers["Mcp-Session-Id"]

    # Enqueue a server message followed by the close sentinel using non-blocking put_nowait
    session = mcp_endpoint.get_session(session_id)
    queued_msg = {"jsonrpc": "2.0", "method": "notifications/message", "params": {"data": "hello"}}
    session["queue"].put_nowait(queued_msg)
    session["queue"].put_nowait(mcp_endpoint._SESSION_CLOSED)

    response = client.get(
        "/mcp",
        headers=auth_headers(api_token, Accept="text/event-stream", **{"Mcp-Session-Id": session_id}),
        buffered=False
    )
    try:
        assert response.status_code == 200
        assert response.mimetype == "text/event-stream"
        assert "Connection" not in response.headers
        buf = bytearray()
        for _ in range(20):
            chunk = next(response.response)
            buf.extend(chunk if isinstance(chunk, bytes) else chunk.encode("utf-8"))
            if b"\n\n" in _normalize_sse_bytes(bytes(buf)):
                break
        else:
            raise AssertionError(f"Incomplete SSE frame: {bytes(buf)!r}")
        # Stream must end immediately after the single queued frame (no extra frames or trailing bytes)
        with pytest.raises(StopIteration):
            next(response.response)
    finally:
        response.close()

    decoded_stream = _normalize_sse_bytes(bytes(buf)).decode("utf-8")
    assert decoded_stream.endswith("\n\n")
    frames = [f for f in decoded_stream.split("\n\n") if f]
    assert len(frames) == 1
    parsed_fields = []
    for line in frames[0].split("\n"):
        field, sep, raw_val = line.partition(":")
        assert sep == ":", f"Malformed SSE field line without colon: {line!r}"
        val = raw_val[1:] if raw_val.startswith(" ") else raw_val
        parsed_fields.append((field, val))
    assert all(not (f == "event" and v == "endpoint") for f, v in parsed_fields)
    assert parsed_fields[0] == ("event", "message")
    data_lines = [val for field, val in parsed_fields[1:] if field == "data"]
    assert len(data_lines) == len(parsed_fields) - 1 and len(data_lines) >= 1
    assert json.loads("\n".join(data_lines)) == queued_msg


def test_mcp_streamable_http_get_rejects_non_sse_accept(client, api_token):
    """GET /mcp with Accept: application/json (excluding text/event-stream) returns 406."""
    resp = client.get(
        "/mcp",
        headers=auth_headers(api_token, Accept="application/json")
    )
    try:
        assert resp.status_code == 406
    finally:
        resp.close()


def test_mcp_max_active_sessions_cap(client, api_token):
    """Creating more than MAX_ACTIVE_SESSIONS concurrent sessions returns 503."""
    for i in range(mcp_endpoint.MAX_ACTIVE_SESSIONS):
        r = client.post(
            "/mcp",
            json={"jsonrpc": "2.0", "id": i + 1, "method": "initialize", "params": init_params("2025-03-26")},
            headers=auth_headers(api_token)
        )
        assert r.status_code == 200

    overflow = client.post(
        "/mcp",
        json={"jsonrpc": "2.0", "id": 999, "method": "initialize", "params": init_params("2025-03-26")},
        headers=auth_headers(api_token)
    )
    assert overflow.status_code == 503


def test_mcp_prompts_and_resources_handlers(client, api_token, tmp_path):
    """Test prompts/get, resources/list, resources/read, and unknown method handling via POST /mcp."""
    # 1. prompts/get for all 3 built-in prompts + unknown + missing name
    for prompt_name, args in [
        ("analyze_network_health", {}),
        ("investigate_device", {"device_identifier": "aa:bb:cc:dd:ee:ff"}),
        ("troubleshoot_connectivity", {"target_ip": "192.168.1.1"}),
    ]:
        r = client.post(
            "/mcp",
            json={"jsonrpc": "2.0", "id": 50, "method": "prompts/get", "params": {"name": prompt_name, "arguments": args}},
            headers=auth_headers(api_token)
        )
        assert r.status_code == 200
        assert "messages" in r.get_json()["result"]

    unknown_prompt = client.post(
        "/mcp",
        json={"jsonrpc": "2.0", "id": 50, "method": "prompts/get", "params": {"name": "unknown_prompt", "arguments": {}}},
        headers=auth_headers(api_token)
    )
    assert unknown_prompt.status_code == 200
    unknown_body = unknown_prompt.get_json()
    if "error" in unknown_body:
        assert unknown_body["error"]["code"] == -32602
    else:
        assert "messages" in unknown_body["result"]

    missing_prompt = client.post(
        "/mcp",
        json={"jsonrpc": "2.0", "id": 51, "method": "prompts/get", "params": {}},
        headers=auth_headers(api_token)
    )
    assert missing_prompt.get_json()["error"]["code"] == -32602

    # 2. resources/list and resources/read with temporary log dir
    log_dir = tmp_path / "logs"
    plugin_dir = log_dir / "plugins"
    plugin_dir.mkdir(parents=True)
    (log_dir / "app.log").write_text("line1\nline2\n", encoding="utf-8")
    (plugin_dir / "arpscan.log").write_text("plugin log line\n", encoding="utf-8")

    with patch.dict("os.environ", {"NETALERTX_LOG": str(log_dir)}):
        res_list = client.post(
            "/mcp",
            json={"jsonrpc": "2.0", "id": 52, "method": "resources/list"},
            headers=auth_headers(api_token)
        )
        uris = [item["uri"] for item in res_list.get_json()["result"]["resources"]]
        assert "netalertx://api/openapi.json" in uris
        assert "netalertx://logs/app.log" in uris
        assert "netalertx://logs/plugins/arpscan.log" in uris

        # Read openapi.json resource
        read_spec = client.post(
            "/mcp",
            json={"jsonrpc": "2.0", "id": 53, "method": "resources/read", "params": {"uri": "netalertx://api/openapi.json"}},
            headers=auth_headers(api_token)
        )
        assert read_spec.status_code == 200
        assert "openapi" in read_spec.get_json()["result"]["contents"][0]["text"]

        # Read app.log resource
        read_log = client.post(
            "/mcp",
            json={"jsonrpc": "2.0", "id": 54, "method": "resources/read", "params": {"uri": "netalertx://logs/app.log"}},
            headers=auth_headers(api_token)
        )
        assert "line1" in read_log.get_json()["result"]["contents"][0]["text"]

        # Path traversal attempt outside log dir
        traversal = client.post(
            "/mcp",
            json={"jsonrpc": "2.0", "id": 55, "method": "resources/read", "params": {"uri": "netalertx://logs/../../etc/passwd"}},
            headers=auth_headers(api_token)
        )
        assert "Access denied" in traversal.get_json()["result"]["contents"][0]["text"]

        # Non-existent log file
        not_found = client.post(
            "/mcp",
            json={"jsonrpc": "2.0", "id": 56, "method": "resources/read", "params": {"uri": "netalertx://logs/missing.log"}},
            headers=auth_headers(api_token)
        )
        assert not_found.get_json()["result"]["contents"][0]["text"] == "File not found"

        # Unknown resource scheme
        unknown_uri = client.post(
            "/mcp",
            json={"jsonrpc": "2.0", "id": 57, "method": "resources/read", "params": {"uri": "netalertx://unknown/item"}},
            headers=auth_headers(api_token)
        )
        assert unknown_uri.get_json()["result"]["contents"][0]["text"] == "Unknown resource type"

    # Missing resource URI
    missing_uri = client.post(
        "/mcp",
        json={"jsonrpc": "2.0", "id": 58, "method": "resources/read", "params": {}},
        headers=auth_headers(api_token)
    )
    assert missing_uri.get_json()["error"]["code"] == -32602

    # Unknown method with id -> -32601
    unknown_method = client.post(
        "/mcp",
        json={"jsonrpc": "2.0", "id": 59, "method": "nonexistent/method"},
        headers=auth_headers(api_token)
    )
    assert unknown_method.get_json()["error"]["code"] == -32601


@patch("api_server.mcp_endpoint.requests")
def test_mcp_execute_tool_http_methods_and_errors(mock_requests, client, api_token):
    """Verify loopback POST URL/body forwarding, tool lookup errors, batch init rejection, and ephemeral GET cleanup."""
    mock_resp = mock_requests.post.return_value
    mock_resp.status_code = 200
    mock_resp.json.return_value = {"success": True}

    route_post = {
        "path": "/device/{mac}",
        "method": "POST",
        "operation_id": "update_device",
        "request_model": None,
    }
    with patch("api_server.mcp_endpoint.find_route_for_tool", return_value=route_post), \
         patch("api_server.mcp_endpoint.is_tool_disabled", return_value=False):
        resp = client.post(
            "/mcp",
            json={
                "jsonrpc": "2.0",
                "id": 60,
                "method": "tools/call",
                "params": {"name": "update_device", "arguments": {"mac": "00:11:22:33:44:55", "devName": "Node"}}
            },
            headers=auth_headers(api_token)
        )
        assert resp.status_code == 200
        assert resp.get_json()["result"]["isError"] is False
        assert mock_requests.post.call_count == 1
        call_url = mock_requests.post.call_args[0][0]
        call_json = mock_requests.post.call_args[1]["json"]
        assert urlparse(call_url).path == "/device/00%3A11%3A22%3A33%3A44%3A55"
        assert call_json == {"devName": "Node"}
        assert mock_requests.post.call_args[1]["headers"]["Authorization"] == f"Bearer {api_token}"
        assert "mac" not in call_json

    # Missing tool name & unknown tool
    no_name = client.post(
        "/mcp",
        json={"jsonrpc": "2.0", "id": 61, "method": "tools/call", "params": {}},
        headers=auth_headers(api_token)
    )
    assert no_name.get_json()["error"]["code"] == -32602

    unknown_tool = client.post(
        "/mcp",
        json={"jsonrpc": "2.0", "id": 62, "method": "tools/call", "params": {"name": "does_not_exist_tool"}},
        headers=auth_headers(api_token)
    )
    assert unknown_tool.get_json()["error"]["code"] == -32601

    # Single-element batch initialize is rejected with 400 (initialize cannot be sent in a batch)
    batch_init = client.post(
        "/mcp",
        json=[{"jsonrpc": "2.0", "id": 63, "method": "initialize", "params": init_params("2025-03-26")}],
        headers=auth_headers(api_token)
    )
    assert batch_init.status_code == 400
    assert "Mcp-Session-Id" not in batch_init.headers

    bad_json = client.post(
        "/mcp",
        data="{bad json",
        content_type="application/json",
        headers=auth_headers(api_token)
    )
    assert bad_json.status_code == 400
    assert bad_json.get_json()["error"]["code"] == -32700

    opt_resp = client.options("/mcp")
    assert opt_resp.status_code == 200

    # Ephemeral GET /mcp (without Mcp-Session-Id) and GET /mcp with unknown session_id
    unknown_get = client.get(
        "/mcp",
        headers=auth_headers(api_token, Accept="text/event-stream", **{"Mcp-Session-Id": "0" * 32}),
        buffered=False,
    )
    try:
        assert unknown_get.status_code == 404
    finally:
        unknown_get.close()
    with patch.object(mcp_endpoint, "SSE_KEEPALIVE_INTERVAL", 0.01):
        eph_resp = client.get("/mcp", headers=auth_headers(api_token, Accept="text/event-stream"), buffered=False)
        eph_sid = None
        try:
            assert eph_resp.status_code == 200
            eph_sid = eph_resp.headers.get("Mcp-Session-Id")
            assert mcp_endpoint.is_valid_session_id(eph_sid)
            keepalive_frame = _read_sse_frame(eph_resp.response)
            assert keepalive_frame.strip() == ": keep-alive"
        finally:
            eph_resp.close()
        assert mcp_endpoint.get_session(eph_sid) is None
        assert mcp_endpoint._active_sse_streams == 0

    # Non-dict JSON body on POST /mcp (e.g. string/integer) and invalid batch element
    assert client.post("/mcp", data='"just a string"', content_type="application/json", headers=auth_headers(api_token)).status_code == 400
    invalid_batch_resp = client.post("/mcp", json=[{"not_jsonrpc": True}], headers=auth_headers(api_token))
    assert invalid_batch_resp.status_code == 200
    assert invalid_batch_resp.get_json()[0]["error"]["code"] == -32600
    assert client.post("/mcp", json={"jsonrpc": "1.0", "id": 1, "method": "ping"}, headers=auth_headers(api_token)).status_code == 400

    # openapi_spec() route handler with X-Forwarded-Prefix
    with app.test_request_context("/openapi.json", headers={"X-Forwarded-Prefix": "/app"}):
        spec_resp = mcp_endpoint.openapi_spec()
        assert spec_resp.status_code == 200
        assert spec_resp.get_json()["servers"][0]["url"] == "/app"

    # Expired session eviction in get_session() (clock override scoped to test thread so sweeper cannot race)
    exp_sid = mcp_endpoint.create_session()
    test_tid = threading.get_ident()
    real_monotonic = mcp_endpoint.time.monotonic
    future_now = real_monotonic() + mcp_endpoint.SESSION_TIMEOUT + 10

    def _thread_scoped_monotonic():
        return future_now if threading.get_ident() == test_tid else real_monotonic()

    with patch.object(mcp_endpoint.time, "monotonic", side_effect=_thread_scoped_monotonic):
        assert exp_sid in mcp_endpoint._mcp_sessions
        assert mcp_endpoint.get_session(exp_sid) is None
        assert exp_sid not in mcp_endpoint._mcp_sessions


def test_mcp_notifications_identified_by_missing_id(client, api_token):
    """Any JSON-RPC request without an 'id' field is a notification and gets HTTP 202 empty body."""
    resp = client.post("/mcp", json={"jsonrpc": "2.0", "method": "ping"}, headers=auth_headers(api_token))
    assert resp.status_code == 202
    assert resp.get_data(as_text=True) == ""

    # In a batch, a non-notifications/* notification must not produce a response entry
    batch = [
        {"jsonrpc": "2.0", "id": 1, "method": "ping"},
        {"jsonrpc": "2.0", "method": "ping"},
    ]
    batch_resp = client.post("/mcp", json=batch, headers=auth_headers(api_token))
    assert batch_resp.status_code == 200
    body = batch_resp.get_json()
    assert len(body) == 1
    assert type(body[0]["id"]) is int and body[0]["id"] == 1


def test_mcp_initialize_error_releases_session(client, api_token):
    """Invalid initialize params return -32602 without retaining a session or returning Mcp-Session-Id."""
    with mcp_endpoint._sessions_lock:
        before_count = len(mcp_endpoint._mcp_sessions)

    resp = client.post(
        "/mcp",
        json={"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": [1]},
        headers=auth_headers(api_token),
    )
    assert resp.status_code == 200
    assert resp.get_json()["error"]["code"] == -32602
    assert "Mcp-Session-Id" not in resp.headers

    with mcp_endpoint._sessions_lock:
        after_count = len(mcp_endpoint._mcp_sessions)
    assert after_count == before_count


def test_mcp_origin_header_validation(client, api_token, monkeypatch):
    """/mcp validates Origin against explicit allowed origins (ignoring wildcard '*') and allows missing Origin."""
    # /mcp's allowed-origin check reads the CORS_ORIGINS setting (via
    # cors_utils.parse_configured_origins()), not the environment variable
    # directly - setting the env var alone has no effect unless ccd() has
    # already re-registered it, which this test isn't exercising. Patching
    # the setting read directly is also a more isolated test of this
    # function's own validation logic, independent of that registration
    # timing (covered separately by test_cors_origins_setting.py).
    monkeypatch.setattr(cors_utils, "get_setting_value_fresh", lambda key, use_cache=True: ["https://allowed.example.com", "*"])

    # No Origin header (non-browser client) is allowed
    ok_no_origin = client.post(
        "/mcp",
        json={"jsonrpc": "2.0", "id": 1, "method": "ping"},
        headers=auth_headers(api_token),
    )
    assert ok_no_origin.status_code == 200

    # Explicitly configured Origin is allowed
    ok_origin = client.post(
        "/mcp",
        json={"jsonrpc": "2.0", "id": 2, "method": "ping"},
        headers=auth_headers(api_token, Origin="https://allowed.example.com"),
    )
    assert ok_origin.status_code == 200

    # Disallowed Origin is rejected with 403 even without auth or with wildcard in CORS_ORIGINS
    bad_origin = client.post(
        "/mcp",
        json={"jsonrpc": "2.0", "id": 3, "method": "ping"},
        headers={"Origin": "https://evil.example.com"},
    )
    assert bad_origin.status_code == 403
    bad_origin_body = bad_origin.get_json()
    assert "id" not in bad_origin_body
    assert "Origin not allowed" in bad_origin_body["error"]["message"]


def test_mcp_get_stream_terminates_on_session_delete(client, api_token):
    """GET /mcp SSE stream terminates cleanly when its session is deleted via DELETE /mcp."""
    init_resp = client.post(
        "/mcp",
        json={"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": init_params("2025-03-26")},
        headers=auth_headers(api_token),
    )
    sid = init_resp.headers["Mcp-Session-Id"]

    with patch.object(mcp_endpoint, "SSE_KEEPALIVE_INTERVAL", 0.05):
        stream_resp = client.get(
            "/mcp",
            headers=auth_headers(api_token, Accept="text/event-stream", **{"Mcp-Session-Id": sid}),
            buffered=False,
        )
        t = None
        try:
            assert stream_resp.status_code == 200
            first_frame = _read_sse_frame(stream_resp.response)
            assert first_frame.strip() == ": keep-alive"

            # Send real HTTP DELETE /mcp on a separate test client in a worker thread
            # so its Flask request context stays isolated from the open stream context.
            delete_status = []
            delete_errors = []

            def _send_delete():
                try:
                    with app.test_client() as del_client:
                        del_resp = del_client.delete(
                            "/mcp",
                            headers=auth_headers(api_token, **{"Mcp-Session-Id": sid}),
                        )
                        delete_status.append(del_resp.status_code)
                except BaseException as exc:
                    delete_errors.append(exc)

            t = threading.Thread(target=_send_delete, daemon=True)
            t.start()
            t.join(timeout=5)
            assert not t.is_alive(), "DELETE worker stalled"
            assert not delete_errors, f"DELETE worker raised: {delete_errors!r}"
            assert delete_status == [200]

            # Next read must raise StopIteration immediately instead of yielding further keepalives
            with pytest.raises(StopIteration):
                next(stream_resp.response)
        finally:
            try:
                stream_resp.close()
            finally:
                if t is not None and t.is_alive():
                    t.join(timeout=15)
                    assert not t.is_alive(), "DELETE worker stalled during teardown"


def test_mcp_batch_per_item_invalid_element_errors(client, api_token):
    """Invalid elements in a JSON-RPC batch return per-item -32600 errors while valid items still execute."""
    batch = [
        {"jsonrpc": "2.0", "id": 1, "method": "ping"},
        42,
        {"jsonrpc": "1.0", "method": "initialize", "id": 2},
    ]
    resp = client.post("/mcp", json=batch, headers=auth_headers(api_token))
    assert resp.status_code == 200
    body = resp.get_json()
    assert len(body) == 3
    by_id = _index_batch_by_id(body)
    assert by_id[1] == {"jsonrpc": "2.0", "id": 1, "result": {}}
    assert None in by_id
    assert by_id[None]["id"] is None
    assert by_id[None]["error"]["code"] == -32600
    assert type(by_id[2]["id"]) is int and by_id[2]["id"] == 2
    assert by_id[2]["error"]["code"] == -32600

    # Batching is rejected under MCP-Protocol-Version: 2025-06-18
    v2025_06_resp = client.post(
        "/mcp",
        json=[{"jsonrpc": "2.0", "id": 1, "method": "ping"}],
        headers=auth_headers(api_token, **{"MCP-Protocol-Version": "2025-06-18"}),
    )
    assert v2025_06_resp.status_code == 400
    assert v2025_06_resp.get_json()["error"]["code"] == -32600


def test_mcp_jsonrpc_edge_cases_and_security(client, api_token, monkeypatch):
    """Cover non-ASCII query token, shared auth fail-closed, falsy params, invalid IDs, expired DELETE, and notification errors."""
    # 1. Valid Bearer token succeeds even when query ?token has non-ASCII characters
    non_ascii_resp = client.post(
        "/mcp?token=%E2%9C%93",
        json={"jsonrpc": "2.0", "id": 1, "method": "ping"},
        headers=auth_headers(api_token),
    )
    assert non_ascii_resp.status_code == 200

    # 2. Explicitly supplied falsy non-object params (e.g. false) are rejected on initialize and release session
    with mcp_endpoint._sessions_lock:
        before = len(mcp_endpoint._mcp_sessions)
    false_init = client.post(
        "/mcp",
        json={"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": False},
        headers=auth_headers(api_token),
    )
    assert false_init.status_code == 200
    assert false_init.get_json()["error"]["code"] == -32602
    assert "Mcp-Session-Id" not in false_init.headers
    with mcp_endpoint._sessions_lock:
        assert len(mcp_endpoint._mcp_sessions) == before

    # 3. Object/boolean IDs are rejected with -32600 and null response id; id=0 is preserved
    bad_id = client.post("/mcp", json={"jsonrpc": "2.0", "id": {}, "method": "ping"}, headers=auth_headers(api_token))
    assert bad_id.status_code == 400
    assert bad_id.get_json()["id"] is None
    assert bad_id.get_json()["error"]["code"] == -32600

    zero_id_notif = client.post(
        "/mcp",
        json={"jsonrpc": "2.0", "id": 0, "method": "notifications/unknown"},
        headers=auth_headers(api_token),
    )
    assert zero_id_notif.status_code == 200
    zero_notif_id = zero_id_notif.get_json()["id"]
    assert type(zero_notif_id) is int and zero_notif_id == 0
    assert zero_id_notif.get_json()["error"]["code"] == -32601

    # 4. DELETE /mcp and delete_session() on an expired-but-unswept session return 404 / False
    #    using a thread-scoped monotonic clock override (independent of container uptime / clock origin).
    test_tid = threading.get_ident()
    real_monotonic = mcp_endpoint.time.monotonic

    exp_sid_helper = mcp_endpoint.create_session()
    future_helper = real_monotonic() + mcp_endpoint.SESSION_TIMEOUT + 10
    with patch.object(
        mcp_endpoint.time,
        "monotonic",
        side_effect=lambda: future_helper if threading.get_ident() == test_tid else real_monotonic(),
    ):
        assert exp_sid_helper in mcp_endpoint._mcp_sessions
        assert mcp_endpoint.delete_session(exp_sid_helper) is False
        assert exp_sid_helper not in mcp_endpoint._mcp_sessions

    exp_sid = mcp_endpoint.create_session()
    future_http = real_monotonic() + mcp_endpoint.SESSION_TIMEOUT + 10
    with patch.object(
        mcp_endpoint.time,
        "monotonic",
        side_effect=lambda: future_http if threading.get_ident() == test_tid else real_monotonic(),
    ), patch("api_server.mcp_endpoint._get_session_protocol_version", return_value=None):
        assert exp_sid in mcp_endpoint._mcp_sessions
        del_exp = client.delete("/mcp", headers=auth_headers(api_token, **{"Mcp-Session-Id": exp_sid}))
    assert del_exp.status_code == 404
    assert exp_sid not in mcp_endpoint._mcp_sessions

    # 5. Notification dispatch raising an internal exception returns HTTP 500 with empty body (no JSON-RPC id)
    with patch("api_server.mcp_endpoint.process_mcp_request", side_effect=RuntimeError("boom")):
        err_notif = client.post(
            "/mcp",
            json={"jsonrpc": "2.0", "method": "ping"},
            headers=auth_headers(api_token),
        )
        assert err_notif.status_code == 500
        assert err_notif.get_data(as_text=True) == ""

    # 6. check_auth() always fails closed when API_TOKEN is unset or shorter than min_token_len
    with patch("api_server.mcp_endpoint.get_setting_value", return_value=""):
        assert mcp_endpoint.check_auth() is False
    with patch("api_server.mcp_endpoint.get_setting_value", return_value="x"), \
         app.test_request_context("/mcp", headers={"Authorization": "Bearer x"}):
        assert mcp_endpoint.check_auth() is False
        assert mcp_endpoint.check_auth(min_token_len=1) is True


def test_mcp_origin_and_id_validation(client, api_token):
    """Verify empty Origin rejection, strict MCP ID validation, HEAD 405, and NaN rejection."""
    empty_origin = client.post(
        "/mcp",
        json={"jsonrpc": "2.0", "id": 1, "method": "ping"},
        headers=auth_headers(api_token, Origin=""),
    )
    assert empty_origin.status_code == 403

    for bad_id in (None, 1.5, True):
        r = client.post(
            "/mcp",
            json={"jsonrpc": "2.0", "id": bad_id, "method": "ping"},
            headers=auth_headers(api_token),
        )
        assert r.status_code == 400
        assert r.get_json()["error"]["code"] == -32600

    assert client.head("/mcp", headers=auth_headers(api_token)).status_code == 405

    nan_resp = client.post(
        "/mcp",
        data='{"jsonrpc":"2.0","id":1,"method":"ping","params":{"x":NaN}}',
        content_type="application/json",
        headers=auth_headers(api_token),
    )
    assert nan_resp.status_code == 400
    assert nan_resp.get_json()["error"]["code"] == -32700


def test_mcp_session_version_and_notification_hardening(client, api_token):
    """Verify session version persistence/mismatch, ID-less initialize, and client response object handling."""
    init_06 = client.post(
        "/mcp",
        json={"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": init_params("2025-06-18")},
        headers=auth_headers(api_token),
    )
    assert init_06.status_code == 200
    sid_06 = init_06.headers["Mcp-Session-Id"]
    try:
        batch_without_header = client.post(
            "/mcp",
            json=[{"jsonrpc": "2.0", "id": 2, "method": "ping"}],
            headers=auth_headers(api_token, **{"Mcp-Session-Id": sid_06}),
        )
        assert batch_without_header.status_code == 400
        assert batch_without_header.get_json()["error"]["code"] == -32600

        mismatch_v = client.post(
            "/mcp",
            json={"jsonrpc": "2.0", "id": 2, "method": "ping"},
            headers=auth_headers(api_token, **{"Mcp-Session-Id": sid_06, "MCP-Protocol-Version": "2025-03-26"}),
        )
        assert mismatch_v.status_code == 400

        vm_notif = client.post(
            "/mcp",
            json={"jsonrpc": "2.0", "method": "notifications/initialized"},
            headers=auth_headers(api_token, **{"Mcp-Session-Id": sid_06, "MCP-Protocol-Version": "2025-03-26"}),
        )
        assert vm_notif.status_code == 400
        assert vm_notif.get_data(as_text=True) == ""
    finally:
        mcp_endpoint.delete_session(sid_06)

    with mcp_endpoint._sessions_lock:
        before = len(mcp_endpoint._mcp_sessions)
    idless_init = client.post(
        "/mcp",
        json={"jsonrpc": "2.0", "method": "initialize", "params": init_params("2025-03-26")},
        headers=auth_headers(api_token),
    )
    assert idless_init.status_code == 400
    assert idless_init.get_data(as_text=True) == ""
    with mcp_endpoint._sessions_lock:
        assert len(mcp_endpoint._mcp_sessions) == before

    mixed_idless_batch = client.post(
        "/mcp",
        json=[
            {"jsonrpc": "2.0", "method": "initialize", "params": init_params("2025-03-26")},
            {"jsonrpc": "2.0", "id": 7, "method": "ping"},
        ],
        headers=auth_headers(api_token),
    )
    assert mixed_idless_batch.status_code == 200
    mixed_body = mixed_idless_batch.get_json()
    assert len(mixed_body) == 1
    mixed_by_id = _index_batch_by_id(mixed_body)
    assert mixed_by_id[7] == {"jsonrpc": "2.0", "id": 7, "result": {}}

    notif_404 = client.post(
        "/mcp",
        json={"jsonrpc": "2.0", "method": "notifications/initialized"},
        headers=auth_headers(api_token, **{"Mcp-Session-Id": "a" * 32}),
    )
    assert notif_404.status_code == 404
    assert notif_404.get_data(as_text=True) == ""

    batch_notif_404 = client.post(
        "/mcp",
        json=[{"jsonrpc": "2.0", "method": "notifications/initialized"}],
        headers=auth_headers(api_token, **{"Mcp-Session-Id": "c" * 32}),
    )
    assert batch_notif_404.status_code == 404
    assert batch_notif_404.get_data(as_text=True) == ""

    dead_batch_06 = client.post(
        "/mcp",
        json=[{"jsonrpc": "2.0", "id": 1, "method": "ping"}],
        headers=auth_headers(api_token, **{"Mcp-Session-Id": "d" * 32, "MCP-Protocol-Version": "2025-06-18"}),
    )
    assert dead_batch_06.status_code == 404

    client_resp_obj = client.post(
        "/mcp",
        json={"jsonrpc": "2.0", "id": 99, "result": {}},
        headers=auth_headers(api_token),
    )
    assert client_resp_obj.status_code == 400
    assert client_resp_obj.get_data(as_text=True) == ""

    dead_client_resp = client.post(
        "/mcp",
        json={"jsonrpc": "2.0", "id": 99, "result": {}},
        headers=auth_headers(api_token, **{"Mcp-Session-Id": "e" * 32}),
    )
    assert dead_client_resp.status_code == 404
    assert dead_client_resp.get_data(as_text=True) == ""

    # Item with result but no id is a malformed request (-32600), not a client response
    idless_result = client.post(
        "/mcp",
        json=[{"jsonrpc": "2.0", "result": {}}],
        headers=auth_headers(api_token),
    )
    assert idless_result.status_code == 200
    assert idless_result.get_json()[0]["error"]["code"] == -32600

    # Unsupported MCP-Protocol-Version on notification returns empty HTTP 400
    unsup_notif = client.post(
        "/mcp",
        json={"jsonrpc": "2.0", "method": "notifications/initialized"},
        headers=auth_headers(api_token, **{"MCP-Protocol-Version": "1999-01-01"}),
    )
    assert unsup_notif.status_code == 400
    assert unsup_notif.get_data(as_text=True) == ""

    # Batch where every item is rejected (e.g. only ID-less initialize) returns empty 400, not 202
    rejected_batch = client.post(
        "/mcp",
        json=[{"jsonrpc": "2.0", "method": "initialize", "params": init_params("2025-03-26")}],
        headers=auth_headers(api_token),
    )
    assert rejected_batch.status_code == 400
    assert rejected_batch.get_data(as_text=True) == ""

    # Notification with invalid non-object params returns empty 400 (not 202) both standalone and in a batch
    bad_notif = client.post(
        "/mcp",
        json={"jsonrpc": "2.0", "method": "ping", "params": [1]},
        headers=auth_headers(api_token),
    )
    assert bad_notif.status_code == 400
    assert bad_notif.get_data(as_text=True) == ""

    bad_notif_batch = client.post(
        "/mcp",
        json=[{"jsonrpc": "2.0", "method": "ping", "params": [1]}],
        headers=auth_headers(api_token),
    )
    assert bad_notif_batch.status_code == 400
    assert bad_notif_batch.get_data(as_text=True) == ""

    # Malformed response containing BOTH result and error gets -32600 in a batch
    both_res_err = client.post(
        "/mcp",
        json=[{"jsonrpc": "2.0", "id": 5, "result": {}, "error": {"code": -1, "message": "x"}}],
        headers=auth_headers(api_token),
    )
    assert both_res_err.status_code == 200
    assert both_res_err.get_json()[0]["error"]["code"] == -32600

    # 2025-06-18 unsupported notification-only batch returns empty 400 (no JSON-RPC id)
    v06_notif_batch = client.post(
        "/mcp",
        json=[{"jsonrpc": "2.0", "method": "notifications/initialized"}],
        headers=auth_headers(api_token, **{"MCP-Protocol-Version": "2025-06-18"}),
    )
    assert v06_notif_batch.status_code == 400
    assert v06_notif_batch.get_data(as_text=True) == ""


def test_mcp_accept_header_negotiation(client, api_token):
    """Verify RFC 9110 Accept quality, parameter specificity, quoted commas, and charset checks."""
    for accept in (
        "text/event-stream;q=0, */*;q=1",
        "text/event-stream; charset=iso-8859-1",
        "text/event-stream;charset=utf-8;q=0, text/event-stream;q=1",
        'text/event-stream;charset="utf\\-8";q=0, text/event-stream;q=1',
        "text/event-stream; q=0; charset=utf-8, text/event-stream; q=1",
        "text/event-stream; version=2",
        "text/event-stream; q=0.9; charset=iso-8859-1",
        'text/plain; note="a,text/event-stream;q=1,b"',
    ):
        resp = client.get("/mcp", headers=auth_headers(api_token, Accept=accept))
        try:
            assert resp.status_code == 406, f"Expected 406 for Accept: {accept}"
        finally:
            resp.close()

    # Terminated session returns 404 on GET /mcp even with unsupported Accept header
    dead_accept = client.get(
        "/mcp",
        headers=auth_headers(api_token, Accept="application/json", **{"Mcp-Session-Id": "f" * 32}),
    )
    try:
        assert dead_accept.status_code == 404
    finally:
        dead_accept.close()


def test_mcp_auth_and_recent_events_compat(client, api_token, monkeypatch):
    """Verify /auth and /graphql fail-closed auth, 1-char token compat, non-ASCII query token, and /events/recent POST."""
    # Direct HTTP checks for /auth and POST /graphql with unset API_TOKEN (even with MCP_TEST_MODE=1)
    monkeypatch.setenv("MCP_TEST_MODE", "1")
    with patch("api_server.api_server_start.get_setting_value", return_value=""), \
         patch("api_server.mcp_endpoint.get_setting_value", return_value=""), \
         patch("api_server.api_server_start.write_notification") as mock_notify:
        assert client.get("/auth").status_code == 403
        assert client.post("/graphql", json={"query": "{ __typename }"}).status_code == 403
        assert client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "ping"}).status_code == 403
        mock_notify.assert_not_called()

    # Non-ASCII Bearer header or query token without a valid token returns 403 (never HTTP 500)
    non_ascii_bearer = client.get("/mcp", headers={"Authorization": "Bearer tökén", "Accept": "text/event-stream"})
    try:
        assert non_ascii_bearer.status_code == 403
    finally:
        non_ascii_bearer.close()
    non_ascii_no_bearer = client.post(
        "/mcp",
        query_string={"token": "bad-\u2713-token"},
        json={"jsonrpc": "2.0", "id": 1, "method": "ping"},
    )
    assert non_ascii_no_bearer.status_code == 403

    # 1-char API_TOKEN succeeds on shared /auth route but is rejected on /mcp even with MCP_TEST_MODE=1
    with patch("api_server.api_server_start.get_setting_value", return_value="x"), \
         patch("api_server.mcp_endpoint.get_setting_value", return_value="x"):
        assert client.get("/auth", headers={"Authorization": "Bearer x"}).status_code == 200
        assert client.post(
            "/mcp",
            json={"jsonrpc": "2.0", "id": 1, "method": "ping"},
            headers={"Authorization": "Bearer x"},
        ).status_code == 403

    padded_q = client.post(
        "/mcp",
        query_string={"token": f"{api_token} "},
        json={"jsonrpc": "2.0", "id": 1, "method": "ping"},
    )
    assert padded_q.status_code == 200

    with patch("api_server.api_server_start.api_events_recent", return_value=({"success": True, "hours": 2}, 200)) as mock_recent:
        ev_resp = client.post("/events/recent?hours=6", json={"hours": 2}, headers=auth_headers(api_token))
        assert ev_resp.status_code == 200
        mock_recent.assert_called_once_with(2)

    with patch("api_server.api_server_start.api_events_recent", return_value=({"success": True, "hours": 6}, 200)) as mock_recent_q:
        ev_q_resp = client.post("/events/recent?hours=6", json={}, headers=auth_headers(api_token))
        assert ev_q_resp.status_code == 200
        mock_recent_q.assert_called_once_with(6)


def test_mcp_sse_stream_capacity_and_route_parity(client, api_token):
    """Verify POST-first route parity in both registration orders, concurrent SSE bounds, and exception slot cleanup."""
    # Match OpenAPI introspection: unsuffixed route has original_operation_id=None
    get_first_registry = [
        {"operation_id": "get_recent_events", "original_operation_id": None, "method": "GET", "path": "/events/recent"},
        {"operation_id": "get_recent_events_post", "original_operation_id": "get_recent_events", "method": "POST", "path": "/events/recent"},
    ]
    post_first_registry = [
        {"operation_id": "get_recent_events", "original_operation_id": None, "method": "POST", "path": "/events/recent"},
        {"operation_id": "get_recent_events_get", "original_operation_id": "get_recent_events", "method": "GET", "path": "/events/recent"},
    ]
    fake_spec = {
        "paths": {
            "/events/recent": {
                "get": {
                    "operationId": "get_recent_events",
                    "x-original-operationId": "get_recent_events",
                    "parameters": [{"name": "get_only_param", "in": "query", "schema": {"type": "string"}}],
                },
                "post": {
                    "operationId": "get_recent_events_post",
                    "x-original-operationId": "get_recent_events",
                    "requestBody": {
                        "content": {
                            "application/json": {
                                "schema": {"type": "object", "properties": {"post_only_hours": {"type": "integer"}}}
                            }
                        }
                    },
                },
            }
        }
    }
    advertised_matches = [t for t in mcp_endpoint.map_openapi_to_mcp_tools(fake_spec) if t["name"] == "get_recent_events"]
    assert len(advertised_matches) == 1
    assert "post_only_hours" in advertised_matches[0]["inputSchema"]["properties"]
    assert "get_only_param" not in advertised_matches[0]["inputSchema"]["properties"]

    # Also verify unsuffixed POST (no x-original-operationId) advertises POST properties via operationId fallback
    post_first_spec = {
        "paths": {
            "/events/recent": {
                "post": {
                    "operationId": "get_recent_events",
                    "requestBody": {
                        "content": {
                            "application/json": {
                                "schema": {"type": "object", "properties": {"post_only_hours": {"type": "integer"}}}
                            }
                        }
                    },
                },
                "get": {
                    "operationId": "get_recent_events_get",
                    "x-original-operationId": "get_recent_events",
                    "parameters": [{"name": "get_only_param", "in": "query", "schema": {"type": "string"}}],
                },
            }
        }
    }
    post_first_matches = [t for t in mcp_endpoint.map_openapi_to_mcp_tools(post_first_spec) if t["name"] == "get_recent_events"]
    assert len(post_first_matches) == 1
    assert "post_only_hours" in post_first_matches[0]["inputSchema"]["properties"]
    assert "get_only_param" not in post_first_matches[0]["inputSchema"]["properties"]
    with patch("api_server.mcp_endpoint.get_registry", return_value=get_first_registry):
        assert mcp_endpoint.find_route_for_tool("get_recent_events")["method"] == "POST"
        assert mcp_endpoint.find_route_for_tool("get_recent_events_post")["method"] == "POST"
    with patch("api_server.mcp_endpoint.get_registry", return_value=post_first_registry):
        assert mcp_endpoint.find_route_for_tool("get_recent_events")["method"] == "POST"
        assert mcp_endpoint.find_route_for_tool("get_recent_events_get")["method"] == "GET"

    # Tied POST routes on different paths must follow OpenAPI earliest-seen path order
    post_on_second_path_registry = [
        {"operation_id": "get_recent_events", "original_operation_id": None, "method": "GET", "path": "/events/recent"},
        {"operation_id": "get_recent_events_other", "original_operation_id": "get_recent_events", "method": "POST", "path": "/events/other"},
        {"operation_id": "get_recent_events_post", "original_operation_id": "get_recent_events", "method": "POST", "path": "/events/recent"},
    ]
    with patch("api_server.mcp_endpoint.get_registry", return_value=post_on_second_path_registry):
        selected = mcp_endpoint.find_route_for_tool("get_recent_events")
        assert selected["method"] == "POST"
        assert selected["path"] == "/events/recent"

    # Oversized notification-only batch returns empty HTTP 400 (no JSON-RPC id)
    oversized_notifs = [
        {"jsonrpc": "2.0", "method": "notifications/initialized"}
        for _ in range(mcp_endpoint.MAX_BATCH_SIZE + 1)
    ]
    over_notif_resp = client.post("/mcp", json=oversized_notifs, headers=auth_headers(api_token))
    assert over_notif_resp.status_code == 400
    assert over_notif_resp.get_data(as_text=True) == ""

    with patch.object(mcp_endpoint, "MAX_ACTIVE_SSE_STREAMS", 0):
        dead_get = client.get(
            "/mcp",
            headers=auth_headers(api_token, Accept="text/event-stream", **{"Mcp-Session-Id": "b" * 32}),
            buffered=False,
        )
        try:
            assert dead_get.status_code == 404
        finally:
            dead_get.close()

    with patch("api_server.mcp_endpoint.create_session", side_effect=OSError("settings vanished")):
        err_get = client.get("/mcp", headers=auth_headers(api_token, Accept="text/event-stream"), buffered=False)
        try:
            assert err_get.status_code == 500
        finally:
            err_get.close()
    assert mcp_endpoint._active_sse_streams == 0

    init_s = client.post(
        "/mcp",
        json={"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": init_params("2025-03-26")},
        headers=auth_headers(api_token),
    )
    sid_s = init_s.headers["Mcp-Session-Id"]
    with patch.object(mcp_endpoint, "MAX_ACTIVE_SSE_STREAMS", 2), \
         patch.object(mcp_endpoint, "SSE_KEEPALIVE_INTERVAL", 0.05):
        s2_ready = threading.Event()
        release_s2 = threading.Event()
        s2_status = []
        s3_status = []
        worker_errors = []

        def _hold_second_stream():
            try:
                with app.test_client() as c2:
                    r2 = c2.get(
                        "/mcp",
                        headers=auth_headers(api_token, Accept="text/event-stream", **{"Mcp-Session-Id": sid_s}),
                        buffered=False,
                    )
                    try:
                        s2_status.append(r2.status_code)
                        s2_ready.set()
                        release_s2.wait()
                    finally:
                        r2.close()
            except BaseException as exc:
                worker_errors.append(("t2", exc))
                s2_ready.set()

        def _check_third_stream():
            try:
                with app.test_client() as c3:
                    r3 = c3.get(
                        "/mcp",
                        headers=auth_headers(api_token, Accept="text/event-stream", **{"Mcp-Session-Id": sid_s}),
                        buffered=False,
                    )
                    try:
                        s3_status.append(r3.status_code)
                    finally:
                        r3.close()
            except BaseException as exc:
                worker_errors.append(("t3", exc))

        s1 = client.get("/mcp", headers=auth_headers(api_token, Accept="text/event-stream", **{"Mcp-Session-Id": sid_s}), buffered=False)
        t2 = threading.Thread(target=_hold_second_stream, daemon=True)
        t3 = threading.Thread(target=_check_third_stream, daemon=True)
        try:
            assert s1.status_code == 200
            t2.start()
            assert s2_ready.wait(timeout=5)
            t3.start()
            t3.join(timeout=5)
            assert not t3.is_alive(), "Third SSE worker stalled"
            # Closing s1 repeatedly while t2 still holds r2 must decrement active count once to 1 and preserve sid_s
            s1.close()
            assert mcp_endpoint._active_sse_streams == 1
            s1.close()
            assert mcp_endpoint._active_sse_streams == 1
            assert mcp_endpoint._is_session_active(sid_s)
        finally:
            release_s2.set()
            try:
                s1.close()
            finally:
                if t2.is_alive():
                    t2.join(timeout=15)
                if t3.is_alive():
                    t3.join(timeout=15)
                assert not t2.is_alive(), "Second SSE worker stalled during teardown"
                assert not t3.is_alive(), "Third SSE worker stalled during teardown"
        assert not worker_errors, f"SSE worker thread(s) raised: {worker_errors!r}"
        assert s2_status == [200]
        assert s3_status == [503]
    mcp_endpoint.delete_session(sid_s)
    assert mcp_endpoint._active_sse_streams == 0


def test_mcp_round13_regression_guards(client, api_token):
    """Verify delete_session log resilience, invalid batch response ID, ID-less tools/call, and 404 before 400."""
    # 1. delete_session() succeeds even if deletion logging raises OSError
    sid_del = mcp_endpoint.create_session()
    with patch.object(mcp_endpoint, "mylog", side_effect=OSError("disk full")):
        assert mcp_endpoint.delete_session(sid_del) is True
    assert mcp_endpoint.delete_session(sid_del) is False

    # 2. Batch item with object-valued response id={} reaches per-item -32600 instead of being skipped
    batch_resp = client.post(
        "/mcp",
        json=[
            {"jsonrpc": "2.0", "id": {}, "result": {}},
            {"jsonrpc": "2.0", "id": 1, "method": "ping"},
        ],
        headers=auth_headers(api_token, **{"MCP-Protocol-Version": "2025-03-26"}),
    )
    assert batch_resp.status_code == 200
    batch_body = batch_resp.get_json()
    assert len(batch_body) == 2
    by_id = _index_batch_by_id(batch_body)
    assert None in by_id and by_id[None]["id"] is None
    assert by_id[None]["error"]["code"] == -32600
    assert by_id[1] == {"jsonrpc": "2.0", "id": 1, "result": {}}

    # 3. ID-less tools/call is rejected with 400 before dispatching the tool; id=0 is preserved
    fake_route = {"path": "/devices", "method": "GET", "operation_id": "set_device_alias", "request_model": None}
    with patch("api_server.mcp_endpoint.find_route_for_tool", return_value=fake_route), \
         patch("api_server.mcp_endpoint._execute_tool", return_value={"content": [{"type": "text", "text": "ok"}], "isError": False}) as mock_exec:
        no_id_call = client.post(
            "/mcp",
            json={"jsonrpc": "2.0", "method": "tools/call", "params": {"name": "set_device_alias", "arguments": {}}},
            headers=auth_headers(api_token),
        )
        assert no_id_call.status_code == 400
        assert no_id_call.get_data(as_text=True) == ""
        mock_exec.assert_not_called()

        zero_id_call = client.post(
            "/mcp",
            json={"jsonrpc": "2.0", "id": 0, "method": "tools/call", "params": {"name": "set_device_alias", "arguments": {}}},
            headers=auth_headers(api_token),
        )
        assert zero_id_call.status_code == 200
        zero_call_id = zero_id_call.get_json()["id"]
        assert type(zero_call_id) is int and zero_call_id == 0
        mock_exec.assert_called_once_with(fake_route, {})

    # 4. Terminated session returns 404 before rejecting malformed single-message envelope; live session returns 400
    init_r = client.post(
        "/mcp",
        json={"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": init_params("2025-06-18")},
        headers=auth_headers(api_token),
    )
    live_sid = init_r.headers["Mcp-Session-Id"]
    bad_live = client.post(
        "/mcp",
        json={"jsonrpc": "1.0", "id": 1, "method": "ping"},
        headers=auth_headers(api_token, **{"Mcp-Session-Id": live_sid}),
    )
    assert bad_live.status_code == 400
    assert client.delete("/mcp", headers=auth_headers(api_token, **{"Mcp-Session-Id": live_sid})).status_code == 200
    bad_dead = client.post(
        "/mcp",
        json={"jsonrpc": "1.0", "id": 1, "method": "ping"},
        headers=auth_headers(api_token, **{"Mcp-Session-Id": live_sid}),
    )
    assert bad_dead.status_code == 404


def test_mcp_round14_regression_guards(client, api_token):
    """Verify mark_session_initialized eviction, authenticated loopback credential forwarding, and initialize 404/400."""
    # 1. mark_session_initialized() evicts an expired session instead of refreshing its activity
    exp_sid = mcp_endpoint.create_session()
    test_tid = threading.get_ident()
    real_monotonic = mcp_endpoint.time.monotonic
    future_now = real_monotonic() + mcp_endpoint.SESSION_TIMEOUT + 10

    def _thread_scoped_monotonic():
        return future_now if threading.get_ident() == test_tid else real_monotonic()

    with patch.object(mcp_endpoint.time, "monotonic", side_effect=_thread_scoped_monotonic):
        assert exp_sid in mcp_endpoint._mcp_sessions
        mcp_endpoint.mark_session_initialized(exp_sid, protocol_version="2025-06-18")
        assert exp_sid not in mcp_endpoint._mcp_sessions

    # 2. Stale Bearer header + valid trimmed query token forwards the valid query token (not stale Bearer)
    #    Use synthetic tokens so the runtime API_TOKEN never appears in failed assertion output.
    synth_token = "synthetic_mcp_token_98765"
    fake_route = {"path": "/devices", "method": "GET", "operation_id": "list_devices", "request_model": None}
    with patch(
        "api_server.mcp_endpoint.get_setting_value",
        side_effect=lambda k, *a, **kw: synth_token if k == "API_TOKEN" else ("20212" if k == "GRAPHQL_PORT" else get_setting_value(k, *a, **kw)),
    ), \
         patch("api_server.mcp_endpoint.find_route_for_tool", return_value=fake_route), \
         patch("api_server.mcp_endpoint.is_tool_disabled", return_value=False), \
         patch("api_server.mcp_endpoint.requests.get") as mock_get:
        mock_get.return_value.status_code = 200
        mock_get.return_value.json.return_value = {"devices": []}
        r_tool = client.post(
            "/mcp",
            query_string={"token": f" {synth_token} "},
            json={"jsonrpc": "2.0", "id": 7, "method": "tools/call", "params": {"name": "list_devices", "arguments": {}}},
            headers={"Authorization": "Bearer synthetic_stale_token_00000"},
        )
        assert r_tool.status_code == 200
        assert r_tool.get_json()["result"]["isError"] is False
        mock_get.assert_called_once()
        forwarded_url = mock_get.call_args[0][0]
        forwarded_headers = mock_get.call_args[1]["headers"]
        assert forwarded_headers["Authorization"] == f"Bearer {synth_token}"
        assert urlparse(forwarded_url).query == ""
        assert not mock_get.call_args[1].get("params")

    # 3. initialize with live session ID -> 400; initialize with terminated session ID -> 404
    init_ok = client.post(
        "/mcp",
        json={"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": init_params("2025-06-18")},
        headers=auth_headers(api_token),
    )
    assert init_ok.status_code == 200
    sid = init_ok.headers["Mcp-Session-Id"]

    reinit_live = client.post(
        "/mcp",
        json={"jsonrpc": "2.0", "id": 2, "method": "initialize", "params": init_params("2025-06-18")},
        headers=auth_headers(api_token, **{"Mcp-Session-Id": sid}),
    )
    assert reinit_live.status_code == 400
    assert reinit_live.get_json()["error"]["code"] == -32600

    assert client.delete("/mcp", headers=auth_headers(api_token, **{"Mcp-Session-Id": sid})).status_code == 200

    reinit_dead = client.post(
        "/mcp",
        json={"jsonrpc": "2.0", "id": 3, "method": "initialize", "params": init_params("2025-06-18")},
        headers=auth_headers(api_token, **{"Mcp-Session-Id": sid}),
    )
    assert reinit_dead.status_code == 404
    assert reinit_dead.get_json()["error"]["code"] == -32001


def test_mcp_round15_regression_guards(client, api_token):
    """Verify initialize handshake validation before session creation, MCP Bearer token checks, and ID-free 413."""
    # 1. Incomplete initialize params return -32602 without calling create_session()
    with patch("api_server.mcp_endpoint.create_session", wraps=mcp_endpoint.create_session) as spy_create:
        for bad_params in [
            {},
            {"protocolVersion": "2025-06-18"},
            {"protocolVersion": "2025-06-18", "capabilities": {}},
            {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "only-name"}},
            {"protocolVersion": "", "capabilities": {}, "clientInfo": {"name": "c", "version": "1"}},
        ]:
            resp = client.post(
                "/mcp",
                json={"jsonrpc": "2.0", "id": 10, "method": "initialize", "params": bad_params},
                headers=auth_headers(api_token),
            )
            assert resp.status_code == 200
            assert resp.get_json()["error"]["code"] == -32602
            assert "Mcp-Session-Id" not in resp.headers
        spy_create.assert_not_called()

    # 2. Non-latin-1 and whitespace-containing API_TOKENs are rejected on /mcp (403);
    #    general routes (/auth) also reject URL query-string tokens (403) per header-only policy
    for bad_mcp_token in ("測試_token_12345", "token with spaces"):
        with patch("api_server.mcp_endpoint.get_setting_value", return_value=bad_mcp_token), \
             patch("api_server.api_server_start.get_setting_value", return_value=bad_mcp_token):
            r_mcp = client.post(
                "/mcp",
                query_string={"token": bad_mcp_token},
                json={"jsonrpc": "2.0", "id": 11, "method": "ping"},
            )
            assert r_mcp.status_code == 403
            r_rest = client.get("/auth", query_string={"token": bad_mcp_token})
            assert r_rest.status_code == 403
    assert client.get("/auth", query_string={"token": api_token}).status_code == 403

    # 3. Oversized notification returns empty HTTP 413 (no JSON-RPC id)
    with patch.object(mcp_endpoint, "MAX_MCP_BODY_BYTES", 32):
        r_413 = client.post(
            "/mcp",
            data=json.dumps({"jsonrpc": "2.0", "method": "notifications/message", "params": {"pad": "x" * 64}}),
            content_type="application/json",
            headers=auth_headers(api_token),
        )
        assert r_413.status_code == 413
        assert r_413.get_data(as_text=True) == ""

    # 4. Batch notification dispatch exception returns empty 500 (not 400)
    with patch("api_server.mcp_endpoint.process_mcp_request", side_effect=RuntimeError("boom")):
        r_batch_err = client.post(
            "/mcp",
            json=[{"jsonrpc": "2.0", "method": "ping"}],
            headers=auth_headers(api_token, **{"MCP-Protocol-Version": "2025-03-26"}),
        )
        assert r_batch_err.status_code == 500
        assert r_batch_err.get_data(as_text=True) == ""

    # 5. ID-less initialize with terminated session returns empty 404; live session returns empty 400
    init_live = client.post(
        "/mcp",
        json={"jsonrpc": "2.0", "id": 12, "method": "initialize", "params": init_params("2025-06-18")},
        headers=auth_headers(api_token),
    )
    sid_16 = init_live.headers["Mcp-Session-Id"]
    r_live_notif = client.post(
        "/mcp",
        json={"jsonrpc": "2.0", "method": "initialize", "params": init_params("2025-06-18")},
        headers=auth_headers(api_token, **{"Mcp-Session-Id": sid_16}),
    )
    assert r_live_notif.status_code == 400
    assert r_live_notif.get_data(as_text=True) == ""

    assert client.delete("/mcp", headers=auth_headers(api_token, **{"Mcp-Session-Id": sid_16})).status_code == 200
    r_dead_notif = client.post(
        "/mcp",
        json={"jsonrpc": "2.0", "method": "initialize", "params": init_params("2025-06-18")},
        headers=auth_headers(api_token, **{"Mcp-Session-Id": sid_16}),
    )
    assert r_dead_notif.status_code == 404
    assert r_dead_notif.get_data(as_text=True) == ""

    # 6. Non-object result in batch response item gets -32600; cancelled without requestId gets 400;
    #    malformed JSON or null body on terminated session gets 404 before 400
    bad_res_batch = client.post(
        "/mcp",
        json=[
            {"jsonrpc": "2.0", "id": 2, "result": False},
            {"jsonrpc": "2.0", "id": 1, "method": "ping"},
        ],
        headers=auth_headers(api_token, **{"MCP-Protocol-Version": "2025-03-26"}),
    )
    assert bad_res_batch.status_code == 200
    bad_res_body = bad_res_batch.get_json()
    assert len(bad_res_body) == 2
    by_id = _index_batch_by_id(bad_res_body)
    assert by_id[2]["error"]["code"] == -32600
    assert by_id[1] == {"jsonrpc": "2.0", "id": 1, "result": {}}

    bad_cancel = client.post(
        "/mcp",
        json={"jsonrpc": "2.0", "method": "notifications/cancelled"},
        headers=auth_headers(api_token),
    )
    assert bad_cancel.status_code == 400
    assert bad_cancel.get_data(as_text=True) == ""

    dead_null = client.post(
        "/mcp",
        data="null",
        content_type="application/json",
        headers=auth_headers(api_token, **{"Mcp-Session-Id": sid_16, "MCP-Protocol-Version": "2025-06-18"}),
    )
    assert dead_null.status_code == 404
    dead_bad_json = client.post(
        "/mcp",
        data="{invalid",
        content_type="application/json",
        headers=auth_headers(api_token, **{"Mcp-Session-Id": sid_16, "MCP-Protocol-Version": "2025-06-18"}),
    )
    assert dead_bad_json.status_code == 404

    # 7. Oversized POST with terminated session returns 404 before 413; create_session OSError returns -32603 with id
    with patch.object(mcp_endpoint, "MAX_MCP_BODY_BYTES", 32):
        dead_413 = client.post(
            "/mcp",
            data=json.dumps({"jsonrpc": "2.0", "id": 13, "method": "ping", "params": {"pad": "x" * 64}}),
            content_type="application/json",
            headers=auth_headers(api_token, **{"Mcp-Session-Id": sid_16, "MCP-Protocol-Version": "2025-06-18"}),
        )
        assert dead_413.status_code == 404

    with patch("api_server.mcp_endpoint.create_session", side_effect=OSError("boom")):
        init_err = client.post(
            "/mcp",
            json={"jsonrpc": "2.0", "id": 14, "method": "initialize", "params": init_params("2025-06-18")},
            headers=auth_headers(api_token),
        )
        assert init_err.status_code == 500
        init_err_id = init_err.get_json()["id"]
        assert type(init_err_id) is int and init_err_id == 14
        assert init_err.get_json()["error"]["code"] == -32603
