---
name: api-development
description: Develop and extend NetAlertX REST API endpoints. Use this when asked to create endpoint, add API route, implement API, or modify API responses.
---

# API Development

## Entry Point

Flask app: `server/api_server/api_server_start.py`

## Existing Routes

- `/device/<mac>` - Single device operations
- `/devices` - Device list
- `/devices/export/{csv,json}` - Export devices
- `/devices/import` - Import devices
- `/devices/totals` - Device counts
- `/devices/by-status` - Devices grouped by status
- `/nettools` - Network utilities
- `/events` - Event log
- `/sessions` - Session management
- `/dbquery` - Database queries
- `/metrics` - Prometheus metrics
- `/sync` - Synchronization
- `/api/auth/login`, `/api/auth/logout`, `/api/auth/session` - session-cookie login/logout/probe (exempt from the gate below - a signed-out caller must be able to reach them)

## Authorization

`is_authorized()` (`api_server_start.py`) accepts either credential, keyed on which one the request actually presents:

- **Machine/Bearer**: `Authorization: Bearer <API_TOKEN>` header. Checked whenever that header is present at all, regardless of cookie state. Retrieve the token via `get_setting_value('API_TOKEN')`.
- **Browser/session cookie**: no `Authorization` header, a valid session cookie (issued by `/api/auth/login`, verified by `server/auth/session.py`), and the required `X-NetAlertX-UI` CSRF header on the request. This is a fallback path, not the only one `newui/` uses: `DevicesPage.tsx`'s `useAuthToken()` fetches a Bearer token through the legacy PHP bridge (`app_config.php`) and sends it via `authHeaders()` (`cells.tsx`) whenever it has one, falling back to the cookie only once that token is rejected or a cookie login succeeds (`preferCookieAuth`).

Add a new route to the existing gate; do not invent a third credential check.

## Response Contract

**MANDATORY:** All responses must include `"success": true|false`

```python
return {"success": False, "error": "Description of what went wrong"}
```

On success:

```python
return {"success": True, "data": result}
```

```python
return {"success": False, "error": "Description of what went wrong"}
```

On success:

```python
return {"success": True, "data": result}
```


**Exception:** The legacy `/device/<mac>` GET endpoint does not follow this contract to maintain backward compatibility with the UI.

## Adding New Endpoints

1. Add route in `server/api_server/` directory
2. Follow authorization pattern
3. Return proper response contract
4. Update UI to read/write JSON cache (don't bypass pipeline)
