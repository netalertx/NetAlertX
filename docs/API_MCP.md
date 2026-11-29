# MCP Server Bridge API

The **MCP (Model Context Protocol) Server Bridge** provides AI assistants with standardized access to NetAlertX functionality through **Streamable HTTP** (`POST /mcp`, `GET /mcp`, `DELETE /mcp`), MCP Tools, Resources, and Prompts. This enables AI systems to query and interact with your network monitoring data in real time.

---

## Overview

The MCP Server Bridge exposes NetAlertX functionality as **MCP Tools**, **Resources**, and **Prompts** that AI assistants can invoke to:

- Search and retrieve device information
- Trigger network discovery and port scans
- Retrieve network topology, events, and session history
- Wake devices via Wake-on-LAN
- Inspect open port information and system logs
- Update device aliases and metadata

All MCP tools dynamically map from the NetAlertX OpenAPI registry (`GET /openapi.json`) and mirror the functionality of standard REST endpoints via JSON-RPC 2.0 calls over `/mcp`.

### Supported Protocol Versions

| Protocol Version | Transport | Status |
|------------------|-----------|--------|
| `2025-06-18` | Streamable HTTP (`/mcp`) | Supported (Current) |
| `2025-03-26` | Streamable HTTP (`/mcp`) | Supported |
| `2024-11-05` | Streamable HTTP (`/mcp`) | Supported |

---

## Architecture Overview

### MCP Connection Flow

```mermaid
graph TB
    A["AI Assistant<br/>(Claude, VS Code, Cursor, Gemini CLI)"] -->|"Streamable HTTP<br/>POST / GET / DELETE /mcp"| B["NetAlertX MCP Server<br/>:20212/mcp"]
    B -->|"JSON-RPC 2.0 Dispatch"| C["MCP Bridge<br/>mcp_endpoint.py"]
    C -->|"Loopback HTTP Tool Calls"| D["NetAlertX REST API<br/>Device / Network / Events"]
    D -->|"JSON Response Data"| C
    C -->|"MCP Result / Event Stream"| B
    B -->|"JSON or text/event-stream"| A
```

### MCP Tool Integration

```mermaid
sequenceDiagram
    participant AI as AI Assistant
    participant MCP as MCP Server (:20212/mcp)
    participant API as NetAlertX Internal API (:20212)
    participant DB as SQLite Database

    AI->>MCP: 1. POST /mcp (initialize)
    MCP-->>AI: 2. 200 OK + Mcp-Session-Id & MCP-Protocol-Version headers
    AI->>MCP: 3. POST /mcp (notifications/initialized + Mcp-Session-Id + MCP-Protocol-Version)
    MCP-->>AI: 4. 202 Accepted
    AI->>MCP: 5. POST /mcp (tools/list + Mcp-Session-Id + MCP-Protocol-Version)
    Note over MCP: 6. In-process get_openapi_spec() lookup (OpenAPI Registry)
    MCP-->>AI: 7. 200 OK (MCP tool definitions)
    AI->>MCP: 8. POST /mcp (tools/call: search_devices_api + Mcp-Session-Id + MCP-Protocol-Version)
    MCP->>API: 9. POST /devices/search
    API->>DB: 10. Query devices
    DB-->>API: 11. Device records
    API-->>MCP: 12. JSON response
    MCP-->>AI: 13. 200 OK (Tool result)
    opt Optional Server-Initiated SSE Stream
        AI->>MCP: 14. GET /mcp (Accept: text/event-stream + Mcp-Session-Id + MCP-Protocol-Version)
        MCP-->>AI: 15. text/event-stream (: keep-alive comments until close/expiry)
    end
    AI->>MCP: 16. DELETE /mcp (Mcp-Session-Id + MCP-Protocol-Version)
    MCP-->>AI: 17. 200 OK ({"success": true, "status": "terminated"})
```

### Component Architecture

```mermaid
graph LR
    subgraph "AI Clients"
        A["Claude Desktop / Code"]
        B["VS Code / Cursor / Gemini CLI"]
        C["Custom MCP SDK Client"]
    end

    subgraph "NetAlertX MCP Server (:20212)"
        D["Streamable HTTP Endpoint<br/>POST / GET / DELETE /mcp"]
        E["OpenAPI Spec Registry<br/>GET /openapi.json"]
    end

    subgraph "NetAlertX REST Routes (:20212)"
        G["Device APIs<br/>/device/* & /devices/*"]
        H["Network Tools<br/>/nettools/*"]
        I["Events & History<br/>/events/* & /sessions/*"]
    end

    subgraph "Backend"
        J["SQLite Database"]
        K["Network Scanners"]
        L["Plugin System"]
    end

    A -.->|"Bearer Auth + Streamable HTTP"| D
    B -.->|"Bearer Auth + Streamable HTTP"| D
    C -.->|"Bearer Auth + Streamable HTTP"| D
    D --> E
    D --> G
    D --> H
    D --> I
    G --> J
    H --> K
    I --> J
```

---

## Authentication

All MCP endpoints require **Bearer token authentication** matching a configured `API_TOKEN` of at least 2 characters after trimming (while shared REST routes still accept 1-character tokens for backward compatibility, `/mcp` rejects tokens shorter than 2 characters with HTTP `403 Forbidden`):

```http
Authorization: Bearer <API_TOKEN>
```

Unauthorized requests return HTTP `403 Forbidden`:

```json
{
  "success": false,
  "error": "Forbidden",
  "message": "ERROR: Not authorized"
}
```

---

## Streamable HTTP Transport (`/mcp`) - Recommended

NetAlertX implements the modern **MCP Streamable HTTP** transport on a single unified endpoint: `/mcp` on the backend API port (`<GRAPHQL_PORT>`, default `20212`), which can be exposed externally through a reverse proxy pointing to that API port.

### Headers

| Header | Direction | Description |
|--------|-----------|-------------|
| `Authorization` | Request | Required. `Bearer <API_TOKEN>`. |
| `Origin` | Request | Optional (sent by browsers). Validated before authentication; disallowed origins receive HTTP `403 Forbidden`. Default allowlist is localhost/loopback (`http://localhost:20211`, `http://localhost:20212`, `http://127.0.0.1:20211`, `http://127.0.0.1:20212`). When accessing `/mcp` from a browser or reverse proxy on another origin, configure explicit comma-separated origins in `CORS_ORIGINS` (wildcard `*` is ignored on `/mcp`). Non-browser clients without an `Origin` header are allowed. |
| `Content-Type` | Request / Response | `application/json` for JSON-RPC POST bodies and responses; `text/event-stream` for SSE streams. |
| `Accept` | Request | Clients should include `application/json, text/event-stream` on `POST /mcp` and `text/event-stream` on `GET /mcp`. |
| `Mcp-Session-Id` | Response & Request | Issued by the server on `initialize` response. Clients pass this header on subsequent `POST`, `GET`, and `DELETE` requests to bind to the active session. |
| `MCP-Protocol-Version` | Request & Response | Negotiated Streamable HTTP protocol version (`2025-06-18` or `2025-03-26`; `2024-11-05` is also accepted as a compatibility extension for older clients). Clients must send the negotiated version on all subsequent HTTP requests; if omitted on a session-bound request, NetAlertX infers the session's negotiated version, and mismatched headers return HTTP `400`. |

### 1. Send JSON-RPC Requests, Notifications, or Batches (`POST /mcp`)

* **POST** `/mcp`

  Accepts a single JSON-RPC 2.0 request, notification, or a JSON array batch of requests/notifications.

  - **`initialize` request**: Creates a new MCP session, negotiates the protocol version (`2025-06-18`, `2025-03-26`, or `2024-11-05`), and returns the session identifier in the `Mcp-Session-Id` response header along with `MCP-Protocol-Version`.
  - **JSON-RPC requests (`tools/list`, `tools/call`, `resources/list`, `resources/read`, `prompts/list`, `prompts/get`, `ping`)**: Returns HTTP `200 OK` with `application/json` regardless of the `Accept` header (`text/event-stream` SSE streaming is provided via `GET /mcp`).
  - **JSON-RPC notifications (`notifications/initialized`, etc.)**: Returns HTTP `202 Accepted` with an empty body.
  - **JSON-RPC batch requests**: Supported on effective protocol versions `2025-03-26` and `2024-11-05` with up to 10 items per batch; batches cannot contain `initialize` (clients must send `initialize` as a standalone request). Returns a JSON array of responses for all request items (or HTTP `202 Accepted` if the batch contains only notifications). When the effective protocol version is `2025-06-18` (whether sent via `MCP-Protocol-Version` or inherited from a live `2025-06-18` session when the header is omitted), batches return HTTP `400 Bad Request` because batching was removed in `2025-06-18`. If a supplied `Mcp-Session-Id` is missing or expired, session validation takes precedence and returns HTTP `404 Not Found` (clients should reinitialize a new session).

### 2. Listen for Server-Initiated Messages (`GET /mcp`)

* **GET** `/mcp`

  Opens an optional Server-Sent Events (`text/event-stream`) stream bound to the session specified in the `Mcp-Session-Id` header. Currently, the stream sends periodic keep-alive comments and remains open until the session is closed or expires after 5 minutes of inactivity (it does not push server-initiated notifications today). Note that SSE keep-alive comments do not refresh session activity; clients that need continuous listening should periodically send a session-bound `ping` request (`POST /mcp` with `Mcp-Session-Id`).

### 3. Terminate an MCP Session (`DELETE /mcp`)

* **DELETE** `/mcp`

  Explicitly closes and cleans up the session identified by the `Mcp-Session-Id` request header. Idle sessions are also automatically cleaned up after 5 minutes of inactivity.

---

## OpenAPI Specification

### Get MCP Tools Specification

* **GET** `/openapi.json`

  Returns the dynamically generated OpenAPI 3.1 specification for all registered NetAlertX REST endpoints and MCP tools, describing the operation IDs, parameters, and schemas for each tool. (Also accessible as an MCP resource at URI `netalertx://api/openapi.json`.)

**Response Example**:

```json
{
  "openapi": "3.1.0",
  "info": {
    "title": "NetAlertX API",
    "version": "2.0.0"
  },
  "servers": [{"url": "/"}],
  "paths": {
    "/devices/latest": {
      "get": {"operationId": "get_latest_device"}
    },
    "/device/{mac}": {
      "get": {"operationId": "get_device_info"}
    },
    "/devices/search": {
      "post": {"operationId": "search_devices_api"}
    }
  }
}
```

---

## Available MCP Tools

### Device Management Tools

| Tool | Underlying REST Route | Description |
|------|-----------------------|-------------|
| `list_devices_by_status_api` | `/devices/by-status` | List devices filtered by online status |
| `get_device_info` | `/device/{mac}` | Get detailed device information by MAC address |
| `search_devices_api` | `/devices/search` | Search devices by MAC, name, vendor, or IP |
| `get_latest_device` | `/devices/latest` | Get the most recently connected device |
| `set_device_alias` | `/device/{mac}/set-alias` | Set a device friendly name (alias) |

### Network Tools

| Tool | Underlying REST Route | Description |
|------|-----------------------|-------------|
| `trigger_network_scan` | `/nettools/trigger-scan` | Trigger a network discovery scan (for example, `ARPSCAN`) |
| `run_nmap_scan` | `/nettools/nmap` | Perform an NMAP scan on a target IP/MAC to identify open ports |
| `get_open_ports` | `/device/open_ports` | Retrieve stored NMAP open ports for a device or IP |
| `wake_on_lan` | `/nettools/wakeonlan` | Wake a device using Wake-on-LAN |
| `get_network_topology` | `/devices/network/topology` | Retrieve the network topology map |

### Event & Monitoring Tools

| Tool | Underlying REST Route | Description |
|------|-----------------------|-------------|
| `get_recent_events` | `/events/recent` | Get events from the last 24 hours |
| `get_last_events` | `/events/last` | Get the 10 most recent events |

---

## Tool Usage Examples

### Search Devices Tool

**Request (`POST /mcp`)**:
```json
{
  "jsonrpc": "2.0",
  "id": "1",
  "method": "tools/call",
  "params": {
    "name": "search_devices_api",
    "arguments": {
      "query": "192.168.1"
    }
  }
}
```

**Response**:
```json
{
  "jsonrpc": "2.0",
  "id": "1",
  "result": {
    "content": [
      {
        "type": "text",
        "text": "{\n  \"success\": true,\n  \"devices\": [\n    {\n      \"devName\": \"Router\",\n      \"devMac\": \"AA:BB:CC:DD:EE:FF\",\n      \"devLastIP\": \"192.168.1.1\"\n    }\n  ]\n}"
      }
    ],
    "isError": false
  }
}
```

### Trigger Network Scan Tool

**Request (`POST /mcp`)**:
```json
{
  "jsonrpc": "2.0",
  "id": "2",
  "method": "tools/call",
  "params": {
    "name": "trigger_network_scan",
    "arguments": {
      "type": "ARPSCAN"
    }
  }
}
```

**Response**:
```json
{
  "jsonrpc": "2.0",
  "id": "2",
  "result": {
    "content": [
      {
        "type": "text",
        "text": "{\n  \"success\": true,\n  \"message\": \"Scan triggered for type: ARPSCAN\"\n}"
      }
    ],
    "isError": false
  }
}
```

### Wake-on-LAN Tool

**Request (`POST /mcp`)**:
```json
{
  "jsonrpc": "2.0",
  "id": "3",
  "method": "tools/call",
  "params": {
    "name": "wake_on_lan",
    "arguments": {
      "devMac": "AA:BB:CC:DD:EE:FF"
    }
  }
}
```

---

## Integration with AI Assistants

### VS Code / GitHub Copilot (`.vscode/mcp.json`)

```json
{
  "servers": {
    "netalertx": {
      "type": "http",
      "url": "http://<HOST>:<GRAPHQL_PORT>/mcp",
      "headers": {
        "Authorization": "Bearer <API_TOKEN>"
      }
    }
  }
}
```

### Cursor / Windsurf (`mcpServers`)

```json
{
  "mcpServers": {
    "netalertx": {
      "type": "http",
      "url": "http://<HOST>:<GRAPHQL_PORT>/mcp",
      "headers": {
        "Authorization": "Bearer <API_TOKEN>"
      }
    }
  }
}
```

### Claude Desktop

`claude_desktop_config.json` only supports local stdio processes configured with `command` and `args` (it does not load HTTP-only `url` entries directly):

- **Public HTTPS endpoint (port 443):** Add NetAlertX under **Customize > Connectors** in Claude Desktop (Anthropic connects to custom connectors from cloud infrastructure, so the server must be publicly reachable over HTTPS on port 443).
- **Private LAN endpoint:** Use a command-based local stdio-to-HTTP bridge (such as `mcp-remote`) in `claude_desktop_config.json` with `command` and `args` pointing to `http://<HOST>:<GRAPHQL_PORT>/mcp` and passing the `Authorization: Bearer <API_TOKEN>` header. For non-loopback LAN `http://` addresses, include `--allow-http` in the `mcp-remote` arguments; note that plain HTTP exposes the bearer token to network interception on untrusted networks (prefer HTTPS via a reverse proxy when possible).

### Gemini CLI (`.gemini/settings.json`)

```json
{
  "mcpServers": {
    "netalertx": {
      "httpUrl": "http://<HOST>:<GRAPHQL_PORT>/mcp",
      "headers": {
        "Authorization": "Bearer <API_TOKEN>"
      }
    }
  }
}
```

### Python MCP SDK (`streamablehttp_client`, SDK v1)

> Install a compatible v1 release of the MCP Python SDK (`pip install "mcp>=1.8.0,<2.0"`), as `streamablehttp_client` was added in 1.8.0 and removed in v2.

```python
import asyncio
from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client

MCP_URL = "http://your-server:<GRAPHQL_PORT>/mcp"
HEADERS = {"Authorization": "Bearer <API_TOKEN>"}


async def main():
    async with streamablehttp_client(MCP_URL, headers=HEADERS) as (read, write, _):
        async with ClientSession(read, write) as session:
            # Initialize MCP session
            await session.initialize()

            # List available tools
            tools = await session.list_tools()
            print(f"Available tools: {[t.name for t in tools.tools]}")

            # Call a tool
            result = await session.call_tool("search_devices_api", {"query": "router"})
            print(f"Search result: {result}")


if __name__ == "__main__":
    asyncio.run(main())
```

### Direct `curl` Workflow (Streamable HTTP)

```bash
# 1. Initialize session and capture Mcp-Session-Id header
curl -i -X POST "http://<HOST>:<GRAPHQL_PORT>/mcp" \
  -H "Authorization: Bearer <API_TOKEN>" \
  -H "Content-Type: application/json" \
  -H "Accept: application/json, text/event-stream" \
  -d '{
    "jsonrpc": "2.0",
    "id": 1,
    "method": "initialize",
    "params": {
      "protocolVersion": "2025-06-18",
      "capabilities": {},
      "clientInfo": {"name": "curl-client", "version": "1.0.0"}
    }
  }'

# 2. Send notifications/initialized before normal tool operations
curl -i -X POST "http://<HOST>:<GRAPHQL_PORT>/mcp" \
  -H "Authorization: Bearer <API_TOKEN>" \
  -H "Content-Type: application/json" \
  -H "Accept: application/json, text/event-stream" \
  -H "Mcp-Session-Id: <SESSION_ID>" \
  -H "MCP-Protocol-Version: 2025-06-18" \
  -d '{
    "jsonrpc": "2.0",
    "method": "notifications/initialized"
  }'

# 3. Call a tool using the returned Mcp-Session-Id
curl -X POST "http://<HOST>:<GRAPHQL_PORT>/mcp" \
  -H "Authorization: Bearer <API_TOKEN>" \
  -H "Content-Type: application/json" \
  -H "Accept: application/json, text/event-stream" \
  -H "Mcp-Session-Id: <SESSION_ID>" \
  -H "MCP-Protocol-Version: 2025-06-18" \
  -d '{
    "jsonrpc": "2.0",
    "id": 2,
    "method": "tools/call",
    "params": {
      "name": "search_devices_api",
      "arguments": {"query": "192.168.1"}
    }
  }'

# 4. Terminate session when finished
curl -X DELETE "http://<HOST>:<GRAPHQL_PORT>/mcp" \
  -H "Authorization: Bearer <API_TOKEN>" \
  -H "Mcp-Session-Id: <SESSION_ID>" \
  -H "MCP-Protocol-Version: 2025-06-18"
```

---

## Error Handling

MCP tool calls return structured error information:

**Error Response**:
```json
{
  "jsonrpc": "2.0",
  "id": "1",
  "result": {
    "content": [
      {
        "type": "text",
        "text": "Error calling tool: Device not found"
      }
    ],
    "isError": true
  }
}
```

**Common Error Types**:
- `401/403` - Authentication failure (missing or invalid `Bearer <API_TOKEN>`)
- `400` - Invalid JSON-RPC payload, invalid parameters, or missing required fields
- `404` - Expired or unknown `Mcp-Session-Id` or resource not found
- `500` - Internal server error

---

## Notes

* All MCP endpoints require the same `Authorization: Bearer <API_TOKEN>` header as REST endpoints.
* **Streamable HTTP (`/mcp`)** is the MCP transport and supports single requests, notifications, JSON-RPC batch arrays, optional `GET /mcp` SSE streams, and explicit session teardown via `DELETE /mcp`.
* Tool schemas are dynamically generated from the OpenAPI registry (`GET /openapi.json`) and validated with Pydantic models before execution.

---

## Related Documentation

* [Main API Overview](API.md) - Core REST API documentation
* [Device API](API_DEVICE.md) - Individual device management
* [Devices Collection API](API_DEVICES.md) - Bulk device operations
* [Network Tools API](API_NETTOOLS.md) - Wake-on-LAN, scans, network utilities
* [Events API](API_EVENTS.md) - Event logging and monitoring
