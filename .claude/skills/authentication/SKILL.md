---
name: netalertx-authentication-tokens
description: Manage and troubleshoot API tokens and authentication-related secrets. Use this when you need to find, rotate, verify, or debug authentication issues (401/403) in NetAlertX.
---

# Authentication

## Purpose ✅
Explain how to locate, validate, rotate, and troubleshoot API tokens and related authentication settings used by NetAlertX.

## Pre-Flight Check (MANDATORY) ⚠️
1. Ensure the backend is running (use devcontainer services or `ps`/systemd checks).
2. Verify the `API_TOKEN` setting can be read with Python (see below).
3. If a token-related error occurs, gather logs (`$NETALERTX_LOG/app.log`, i.e. `/tmp/log/app.log` by default - see `server/config_paths.py`; nginx logs) before changing secrets.

## Retrieve the API token (Python - preferred) 🐍
Always use Python helpers to read secrets to avoid accidental exposure in shells or logs:

```python
from helper import get_setting_value
token = get_setting_value("API_TOKEN")
```

If you must inspect from a running container (read-only), use:

```bash
docker exec <CONTAINER_ID> python3 -c "from helper import get_setting_value; print(get_setting_value('API_TOKEN'))"
```

You can also check the runtime config file:

```bash
docker exec <CONTAINER_ID> sh -c 'grep API_TOKEN "$NETALERTX_CONFIG/app.conf"'  # expands inside the container; defaults to /data/config/app.conf
```

## Rotate / Generate a new token 🔁
- **Check for `APP_CONF_OVERRIDE` first.** If the container's `APP_CONF_OVERRIDE` env var sets `API_TOKEN`, neither method below actually rotates it on its own: the entrypoint rewrites `app_conf_override.json` from that env var on every container start (`install/production-filesystem/entrypoint.d/35-apply-conf-override.sh`), and `importConfigs()` applies it with `ccd(..., forceDefault=True)` (`server/initialise.py`), which always wins over whatever is in `app.conf` for the Python API - a plain `docker restart` reuses the same environment and silently restores the old token there. Change the value in the container's own definition (env var/compose file/secret) and recreate the container (not just restart it). **Also update `API_TOKEN` in `$NETALERTX_CONFIG/app.conf` to the same new value** - the override is never written back into that file, and the PHP endpoints (`front/php/templates/security.php`'s Bearer check, reached by anything under `front/php/server/`, including `query_config.php` which can read arbitrary files from the config directory) read `API_TOKEN` only from `app.conf` directly, with no knowledge of the override at all. Skipping this step leaves the *old* token still accepted on every PHP-bridged endpoint even after the override has fully rotated the Python side.
- Preferred (when `API_TOKEN` isn't set via `APP_CONF_OVERRIDE`): Use the web UI (Settings / General, `API_TOKEN`'s own category per `server/initialise.py`) and click **Generate** - this only fills the field client-side (`generateApiToken()` in `front/js/ui_components.js`); it is not persisted until you click **Save** on the settings page. The Bearer check (`is_authorized()` in `api_server_start.py`, and the MCP transport's own check in `mcp_endpoint.py`) reads `API_TOKEN` with `use_cache=False` specifically so this takes effect on the very next request - without that, `get_setting_value()`'s default caching (`SETTINGS_SECONDARYCACHE`, `server/helper.py`) would keep accepting the old token indefinitely, since nothing else on that request path ever triggers the cache-clear side effect that would otherwise require. A new rotation still needs `conf.mySettings` itself to have picked up the change first, which happens on the main loop's next cycle (every 5-20s, `server/__main__.py`) - so a save, then a brief wait, not an immediate in-process change, but genuinely bounded, not indefinite.
- Manual (same caveat applies): Edit `$NETALERTX_CONFIG/app.conf` (`/data/config/app.conf` by default) - the same main-loop cycle picks it up within seconds; restart the backend only if you want it to apply immediately.
- **If the old token may have leaked and a PHP session was already established with it** (the Bearer branch in `front/php/templates/security.php` stamps `$_SESSION['login'] = 1` with a policy fingerprint, not an `API_TOKEN` fingerprint - rotating the token does not touch that session), restarting `php-fpm` or the whole backend is **not** enough: PHP sessions here are file-backed (`session.save_path`, `/tmp/run/tmp` per `install/production-filesystem/services/config/php/php-fpm.d/www.conf`) and restarting the *process* doesn't touch files already on disk - confirmed live that session files from hours earlier survive a php-fpm restart untouched. Delete the session files themselves (`rm -f /tmp/run/tmp/sess_*` inside the container, adjusting the path if `session.save_path` was changed) to actually revoke them, or recreate the container (a full container restart, not just restarting a service inside it, clears that tmpfs path).
- **If the browser-session signing secret itself may have leaked** - e.g. via `query_config.php` (which serves any readable file under `$NETALERTX_CONFIG` to any authenticated caller; `auth_session_secret` lives in that same directory as `app.conf`, and this specific filename is now explicitly blocklisted there, but a secret exposed before that fix, or via any other route - backup, log capture, shared config volume - is still compromised) - treat it as full session-forgery, not just a leaked-token incident: whoever holds it can sign their own admin session payload with any `exp`/`policy` they choose (`server/auth/session.py`), bypassing password/LDAP protection entirely, and this survives an `API_TOKEN` rotation untouched since session validation never consults `API_TOKEN` at all. Block access first (take the service offline or firewall it off) - rotating credentials while the leaked ones are still being accepted doesn't close the window - then, in order: 1) rotate `API_TOKEN` as above; 2) revoke existing PHP sessions (delete `/tmp/run/tmp/sess_*`, or recreate the container); 3) rotate the signing secret: either delete `$NETALERTX_CONFIG/auth_session_secret` so `load_session_secret()` generates a fresh one on the next startup, or - if set - replace the `AUTH_SESSION_SECRET` environment override with a new value of **exactly 64 hexadecimal characters** (e.g. `python3 -c "import secrets; print(secrets.token_hex(32))"`) - `_parse_secret_hex()` rejects anything else outright, and a backend that can't load its signing secret can't issue or validate browser-cookie sessions at all, breaking that auth path entirely rather than just leaving it unrotated; either way this invalidates every outstanding browser session cookie immediately, not just ones a PHP session was bridged from; 4) restart the backend if the secret came from the file (the next `load_session_secret()` call picks it up) - but if it came from the `AUTH_SESSION_SECRET` environment override, **recreate the container**, not just restart it: the same caveat as `APP_CONF_OVERRIDE` above applies - a plain restart reuses the same environment and keeps validating sessions against the old secret; 5) only then reopen access.
- After rotation: verify the value with `get_setting_value('API_TOKEN')` and update any clients or sync nodes to use the new token.

## Session-cookie auth (the `newui/` browser path) 🍪
A second, independent credential exists alongside the Bearer token: `/api/auth/login` issues a signed, stateless session cookie (`server/auth/session.py`), verified on every `/server/*` call by `is_authorized()` (`api_server_start.py`) whenever no `Authorization` header is present. A cookie-authenticated request also needs the `X-NetAlertX-UI` header (any value) - without it, `is_authorized()` rejects it even with a valid cookie. `/api/auth/logout` clears the cookie; `/api/auth/session` (GET) reports whether the current cookie is valid, for a signed-in-or-not UI check. Password protection (`SETPWD_enable_password`) OR LDAP (`LDAP_enabled`) gates whether `/api/auth/login` checks a real credential at all - only when *both* are disabled does it issue a session to anyone who reaches it. The session is also bound to the SETPWD_enable_password/LDAP_enabled policy in effect when it was issued (a fingerprint embedded in the signed payload, re-checked fresh on every request) - toggling either setting invalidates a session issued under the old policy almost immediately, including one already bridged into a legacy PHP login (`front/php/templates/security.php`). Two edge cases: a session issued before this mechanism existed has no fingerprint to compare and keeps validating normally until its own 24h expiry; and a session issued after a policy change can revalidate if the policy is changed back to its original combination before that session expires - the fingerprint reflects the current policy, not a record of every change. This 24h grace period is Flask-cookie-specific - a legacy PHP session with no fingerprint stamp at all is treated as stale immediately instead, since PHP session lifetime isn't bounded the clean way a signed cookie's own expiry is.

## Troubleshooting 401 / 403 Errors 🔍
1. Confirm backend is running and reachable.
2. Identify which credential the failing request is actually using - an `Authorization` header present at all always takes that branch, cookie or not.
3. **Bearer path:** confirm `get_setting_value('API_TOKEN')` returns a non-empty value, and that the client sends the header exactly: `Authorization: Bearer <API_TOKEN>`.
4. **Session-cookie path:** confirm the `X-NetAlertX-UI` header is present on the request, and that the cookie hasn't expired (`/api/auth/session` reports this without triggering an alert) or been rejected as tampered (which does alert, same as a bad Bearer token). A third, equally routine reason: the SETPWD_enable_password/LDAP_enabled policy changed since the cookie was issued (either setting, not just SETPWD_enable_password) - also reported as expired, not tampered, and expected if someone toggled protection recently.
5. Check `$NETALERTX_LOG/app.log` (`/tmp/log/app.log` by default) and plugin logs (e.g., sync plugin) for "Incorrect API Token" or "Unauthorized access attempt" messages.
6. If using multiple nodes, ensure the token matches across nodes for sync operations (sync nodes always use the Bearer path, never the session cookie).
7. If token appears missing or incorrect, rotate via UI or update `app.conf` and re-verify.

## Best Practices & Security 🔐
- Never commit tokens to source control or paste them in public issues. Redact tokens when sharing logs.
- Rotate tokens when a secret leak is suspected or per your security policy.
- Use `get_setting_value()` in tests and scripts - do not hardcode secrets.

## Related Skills & Docs 📚
- `testing-workflow` - how to use `API_TOKEN` in tests
- `settings-management` - where settings live and how they are managed
- Docs: `docs/API.md`, `docs/API_OLD.md`, `docs/API_SSE.md`

---
_Last updated: 2026-12-31_
