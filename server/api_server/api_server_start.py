import threading
import time
import sys
import os
import re
import json
import base64
import binascii
import logging
from datetime import timedelta

import conf
from const import fullConfFolder
from utils.atomic_write import write_file_atomically, PublishedButNotSyncedError

# flake8: noqa: E402

from flask import Flask, g, redirect, request, jsonify, url_for, Response
from models.device_instance import DeviceInstance  # noqa: E402
from models.device_history_instance import DevicesHistoryInstance  # noqa: E402
from flask_cors import CORS
from werkzeug.exceptions import HTTPException

# Register NetAlertX directories
INSTALL_PATH = os.getenv("NETALERTX_APP", "/app")
sys.path.extend([f"{INSTALL_PATH}/server/plugins", f"{INSTALL_PATH}/server"])

from logger import mylog, sanitize_for_log  # noqa: E402 [flake8 lint suppression]
from helper import (  # noqa: E402 [flake8 lint suppression]
    get_setting_value, get_setting_values_fresh, get_env_setting_value, getBuildTimeStampAndVersion,
)
from app_conf_restore import export_app_conf, restore_app_conf, AppConfRestoreError  # noqa: E402
from db.db_helper import get_date_from_period  # noqa: E402 [flake8 lint suppression]
from app_state import updateState  # noqa: E402 [flake8 lint suppression]
from utils.datetime_utils import timeNowUTC  # noqa: E402 [flake8 lint suppression]
from auth.manager import AuthManager  # noqa: E402 [flake8 lint suppression]
# Imported as a module alias because `create_session` here is the *device*
# session endpoint, a completely unrelated concept to a browser session.
from auth import session as auth_session  # noqa: E402 [flake8 lint suppression]
from auth.session import SessionStatus, admin_principal  # noqa: E402 [flake8 lint suppression]

from .graphql_endpoint import devicesSchema  # noqa: E402 [flake8 lint suppression]
from .history_endpoint import delete_online_history  # noqa: E402 [flake8 lint suppression]
from .prometheus_endpoint import get_metric_stats  # noqa: E402 [flake8 lint suppression]
from .sessions_endpoint import (  # noqa: E402 [flake8 lint suppression]
    get_sessions,
    delete_session,
    create_session,
    get_sessions_calendar,
    get_device_sessions,
    get_session_events
)
from .nettools_endpoint import (  # noqa: E402 [flake8 lint suppression]
    wakeonlan,
    traceroute,
    speedtest,
    nslookup,
    nmap_scan,
    internet_info,
    network_interfaces
)
from .dbquery_endpoint import read_query, write_query, update_query, delete_query  # noqa: E402 [flake8 lint suppression]
from .sync_endpoint import handle_sync_post, handle_sync_get  # noqa: E402 [flake8 lint suppression]
from .logs_endpoint import clean_log  # noqa: E402 [flake8 lint suppression]
from .health_endpoint import get_health_status  # noqa: E402 [flake8 lint suppression]
from .languages_endpoint import get_languages  # noqa: E402 [flake8 lint suppression]
from models.plugin_object_instance import PluginObjectInstance  # noqa: E402 [flake8 lint suppression]
from models.user_events_queue_instance import UserEventsQueueInstance  # noqa: E402 [flake8 lint suppression]

from models.event_instance import EventInstance  # noqa: E402 [flake8 lint suppression]
from plugin_helper import is_mac, normalize_mac  # noqa: E402 [flake8 lint suppression]
from messaging.in_app import (  # noqa: E402 [flake8 lint suppression]
    write_notification,
    mark_all_notifications_read,
    delete_notifications,
    get_unread_notifications,
    delete_notification,
    mark_notification_as_read
)
from .mcp_endpoint import (
    check_auth as check_mcp_auth,
    _is_allowed_mcp_origin,
    mcp_streamable_http,
    openapi_spec,
    get_openapi_spec,
)
from . import cors_utils  # noqa: E402 [flake8 lint suppression]
# validation and schemas for MCP v2
from .openapi.validation import validate_request  # noqa: E402 [flake8 lint suppression]
from .openapi.schemas import (  # noqa: E402 [flake8 lint suppression]
    DeviceSearchRequest, DeviceSearchResponse,
    DeviceListRequest, DeviceListResponse,
    DeviceListAllRequest,
    DeviceListWrapperResponse,
    DeviceExportResponse,
    DeviceUpdateRequest,
    DeviceInfo,
    BaseResponse, DeviceTotalsResponse,
    DeviceTotalsNamedResponse,
    EventsTotalsNamedResponse,
    DeleteDevicesRequest,
    DeviceImportResponse, UpdateDeviceColumnRequest,
    LockDeviceFieldRequest, UnlockDeviceFieldsRequest,
    CopyDeviceRequest, TriggerScanRequest,
    PauseScanRequest, PauseScanResponse, ResumeScanResponse,
    OpenPortsRequest,
    OpenPortsResponse, WakeOnLanRequest,
    WakeOnLanResponse, TracerouteRequest,
    TracerouteResponse, NmapScanRequest, NmapScanResponse,
    NslookupRequest, NslookupResponse,
    RecentEventsResponse, LastEventsResponse,
    NetworkTopologyResponse,
    InternetInfoResponse, NetworkInterfacesResponse,
    HealthCheckResponse,
    CreateEventRequest, CreateSessionRequest,
    DeleteSessionRequest, CreateNotificationRequest,
    SyncPushRequest, SyncPullResponse,
    DbQueryRequest, DbQueryResponse,
    DbQueryUpdateRequest, DbQueryDeleteRequest,
    AddToQueueRequest, GetSettingResponse,
    RecentEventsRequest, SetDeviceAliasRequest,
    EventListRequest,
    LanguagesResponse,
    PluginStatsResponse,
    LoginRequest, LoginResponse,
    SessionStatusResponse,
    AppConfImportResponse,
    WorkflowImportResponse,
)

from .sse_endpoint import (  # noqa: E402 [flake8 lint suppression]
    create_sse_endpoint
)
# tools and mcp routes have been moved into this module (api_server_start)

# Flask application
app = Flask(__name__)

# ---------------------------------------------------------------------------
# Brute-force rate limiter for the login endpoint
# ---------------------------------------------------------------------------
_failed_logins_lock = threading.Lock()
_failed_logins: dict[str, list[float]] = {}  # IP -> list of failure timestamps
_MAX_FAILED_ATTEMPTS = 5
_LOCKOUT_WINDOW_SECONDS = 300  # 5 minutes
# Same trusted-local-proxy set the session cookie's Secure/Origin decisions
# use, kept as one definition rather than two that can drift apart.
_TRUSTED_LOGIN_PROXIES = auth_session.TRUSTED_LOCAL_PROXIES

# Required on every cookie-authenticated request. A cross-site form post or
# simple cross-site fetch cannot set an arbitrary header without the target
# granting CORS permission, so its presence is an independent CSRF control
# alongside SameSite=Strict and the Origin checks.
UI_CSRF_HEADER = "X-NetAlertX-UI"


def _has_ui_csrf_header() -> bool:
    """Return whether the request carries the custom header cookie auth requires."""
    return bool(request.headers.get(UI_CSRF_HEADER, "").strip())


def _is_password_protection_enabled() -> bool:
    """Return whether a credential must be checked before issuing a session.

    True when either SETPWD_enable_password or LDAP_enabled is true -
    matching front/php/templates/security.php:168-171's nax_WebProtection
    rule exactly. LDAP_enabled must force this on regardless of
    SETPWD_enable_password: AuthManager.authenticate() already dispatches to
    LdapProvider whenever LDAP_enabled is true, independent of that other
    setting, so checking SETPWD_enable_password alone would let an LDAP-only
    deployment (SETPWD_enable_password left at its plugin default of False)
    skip all credential checking and issue an admin session to anyone, with
    no LDAP bind ever attempted. Read from settings only - never from
    anything the browser supplies, since this decides whether a password is
    checked at all.

    Delegates to get_setting_values_fresh() for both keys together rather
    than two independent get_setting_value_fresh() calls (or reading
    app.conf directly here itself) - both keys must come from the *same*
    app.conf snapshot. Two independent reads are a TOCTOU gap: a settings
    save landing between them could make the first read see the old value
    of one key and the second read see the new value of the other,
    producing a combined "both false" answer even though every real
    on-disk configuration, before and after the save, requires a
    credential (e.g. SETPWD_enable_password=False/LDAP_enabled=True before
    the save, SETPWD_enable_password=True/LDAP_enabled=False after it -
    either order of reads across that save still means "protection
    required", but two independently-timed reads could land on the old
    value of one and the new value of the other). get_setting_values_fresh()
    takes one snapshot and resolves both keys against it, closing that
    window. See its own docstring for the override-precedence and
    app.conf-direct-read mechanics (including why app_conf_override.json
    is checked first: APP_CONF_OVERRIDE is a real, documented way to set
    either setting - e.g. LDAP_enabled - without ever writing a matching
    line into app.conf at all; security.php has no such check and reads
    app.conf only, so a protection setting enabled solely via
    APP_CONF_OVERRIDE is a pre-existing gap on the PHP side this function
    cannot close by itself - this only ensures the two already-converged
    checks, see this function's own history, don't newly diverge from
    each other over it).
    """
    values = get_setting_values_fresh(
        ["SETPWD_enable_password", "LDAP_enabled"],
        defaults={"SETPWD_enable_password": False, "LDAP_enabled": False},
        use_cache=False,
    )
    return bool(values["SETPWD_enable_password"]) or bool(values["LDAP_enabled"])


def _get_login_client_ip() -> str:
    """Return the client IP for login rate limiting.

    Only honors X-Forwarded-For when the direct peer (request.remote_addr)
    is the trusted local PHP relay on loopback (127.0.0.1 / ::1).
    """
    remote_addr = (request.remote_addr or "").strip()
    if remote_addr in _TRUSTED_LOGIN_PROXIES:
        forwarded_for = request.headers.get("X-Forwarded-For", "").strip()
        if forwarded_for:
            first_ip = forwarded_for.split(",")[0].strip()
            if first_ip:
                return first_ip
    return remote_addr or "unknown"


def _record_failed_login(ip: str) -> None:
    """Record a failed login attempt for rate limiting."""
    now = time.monotonic()
    with _failed_logins_lock:
        attempts = _failed_logins.setdefault(ip, [])
        attempts.append(now)
        # Prune old entries outside the window
        _failed_logins[ip] = [t for t in attempts if now - t < _LOCKOUT_WINDOW_SECONDS]


def _is_rate_limited(ip: str) -> bool:
    """Check if an IP has exceeded the max failed login attempts."""
    now = time.monotonic()
    with _failed_logins_lock:
        attempts = _failed_logins.get(ip, [])
        recent = [t for t in attempts if now - t < _LOCKOUT_WINDOW_SECONDS]
        _failed_logins[ip] = recent
        return len(recent) >= _MAX_FAILED_ATTEMPTS


def _clear_failed_logins(ip: str) -> None:
    """Clear failed login history on successful auth."""
    with _failed_logins_lock:
        _failed_logins.pop(ip, None)


def _try_reserve_login_attempt(ip: str) -> bool:
    """Atomically check rate limit and reserve a login attempt slot under lock.

    Returns True if the attempt is permitted (and recorded), or False if the
    IP has already reached _MAX_FAILED_ATTEMPTS within _LOCKOUT_WINDOW_SECONDS.
    """
    now = time.monotonic()
    with _failed_logins_lock:
        attempts = _failed_logins.get(ip, [])
        recent = [t for t in attempts if now - t < _LOCKOUT_WINDOW_SECONDS]
        if len(recent) >= _MAX_FAILED_ATTEMPTS:
            _failed_logins[ip] = recent
            return False
        recent.append(now)
        _failed_logins[ip] = recent
        return True


def _request_effective_origin() -> str:
    """Return the origin of the page a same-origin browser request came from.

    Built from this same request's own ``Host`` plus the scheme the trusted
    local proxy reported, so it is always a comparison of the request against
    itself - no canonical-URL setting, and correct for localhost, a LAN IP and
    a real hostname alike.
    """
    scheme = "https" if auth_session.is_secure_request(request) else "http"
    return f"{scheme}://{request.host}".rstrip("/")


def _is_allowed_browser_origin() -> bool:
    """Validate the Origin header on a cookie-authenticated request.

    Used both by /api/auth/login and by is_authorized()'s general cookie
    branch: CORS (supports_credentials=True + the default CORS_ORIGINS=["*"])
    only controls whether a cross-origin response is *readable* by the
    caller's JS, not whether the request is *authorized* - a same-site
    sibling on a different port still gets this app's SameSite=Strict cookie
    attached (cookies aren't port-isolated) and can set the fixed,
    no-secret-required UI_CSRF_HEADER itself, so without this check CORS's
    own permissiveness would stand in as an authorization control it was
    never meant to be.

    A request with no Origin at all (a script, or the legacy PHP relay) is
    allowed - only a browser sets it. A present Origin must either match the
    request's own effective origin, or be a deliberately configured foreign
    origin. A literal ``"*"`` in the configured list is never read as "accept
    anything" here: a wildcard CORS entry and an open origin check are
    not the same risk tolerance.
    """
    origin = request.headers.get("Origin", "").strip().rstrip("/")
    if not origin:
        return True
    if origin == _request_effective_origin():
        return True
    return origin in {configured for configured in _cors_origins if configured != "*"}


def _session_response(body: dict):
    """Return *body* as a 200 response carrying a freshly issued session cookie.

    The cookie's identity is always the one recognised admin, never a value
    taken from the request - letting a caller choose the identity the server
    then trusts would be a privilege-escalation path the moment a second
    identity ever exists.
    """
    response = jsonify(body)
    auth_session.set_session_cookie(response, auth_session.create_session(admin_principal()), request)
    return response, 200


@app.errorhandler(500)
@app.errorhandler(Exception)
def handle_500_error(e):
    """Global error handler for uncaught exceptions."""
    if isinstance(e, HTTPException):
        return e
    mylog("none", [f"[API] Uncaught exception: {e}"])
    return jsonify({
        "success": False,
        "error": "Internal Server Error",
        "message": "Something went wrong on the server"
    }), 500


# Localhost ports commonly used in development, applied when nothing is
# configured. The literal "*" entry keeps today's permissive behaviour; it is
# a known, deliberately deferred weakness rather than an oversight - see the
# CORS_ORIGINS setting's own description for the migration note operators see.
_DEFAULT_CORS_ORIGINS = [
    "http://localhost:20211",
    "http://localhost:20212",
    "http://127.0.0.1:20211",
    "http://127.0.0.1:20212",
    "*"                          #  Allow all origins as last resort
]

# -------------------------------------------------------------------------------
# Module-import-time settings hazard - read before adding any new global here.
#
# This module is imported transitively from __main__.py (via `from api import
# ...` -> `from api_server.api_server_start import start_server`) at the very
# top of that file, before importConfigs() has ever run. conf.mySettings is
# still empty and table_settings.json (apiPath, tmpfs) does not exist yet on a
# fresh boot, so get_setting_value() for anything not yet cached resolves to
# its bare default at this point, silently, with no exception.
#
# A bare module-level assignment from get_setting_value()/os.environ.get() is
# therefore never safe here if the value matters - it freezes whatever the
# default happened to be for the rest of the process's life.
#
# Anything that genuinely needs a Settings-UI value as global/module state
# belongs in _configure_after_settings_ready() below, called once from
# start_server() - after importConfigs() has run, strictly before the first
# request can arrive. See that function for the current members.
# -------------------------------------------------------------------------------

#: Resolved allowed-origin list. Replaced by configure_cors() once user
#: settings are available; the import-time value is the unconfigured default.
_cors_origins = list(_DEFAULT_CORS_ORIGINS)


def _resolve_cors_origins():
    """Return the configured allowed-origin list - fails closed, never reopens to the dev defaults.

    The actual parsing is shared with mcp_endpoint.py's own, stricter Origin
    check (cors_utils.parse_configured_origins()). Deliberately does not
    fall back to _DEFAULT_CORS_ORIGINS when the configured value parses to
    empty: the untouched ccd() default is itself "*" (CORS_ORIGINS's own
    registered default_value, Decision B's staged rollout), which already
    parses non-empty on its own - so reaching an empty result here always
    means an operator has already configured something that filtered down
    to nothing (an explicit empty list, meaning "allow no cross-origin
    access", or a malformed/scheme-less entry). Falling back to the
    permissive default in either case would silently invert a deliberate
    lockdown into the most open possible config, or turn a typo into a
    security hole instead of surfacing it.
    """
    return cors_utils.parse_configured_origins()


def _configure_after_settings_ready():
    """Run every settings-dependent global's setup, exactly once, from start_server().

    The single named checkpoint for the hazard documented above _cors_origins:
    anything in this file that reads a Settings-UI value into module/global
    state must happen here, never as a bare module-level assignment. Current
    members, in order:

    - auth_session.load_session_secret() - resolve/generate the browser-session
      signing secret before a single request can arrive.
    - configure_cors() - the cross-origin policy, which needs the same ordering
      for the same reason (see its own docstring for the mechanism).

    Called once from start_server(), guarded by the same graphQLServerStarted
    check that already ensures start_server()'s body only runs once per process.

    load_session_secret() failing (a malformed AUTH_SESSION_SECRET, an
    unreadable secret file, or a filesystem without hard-link support - the
    CIFS/SMB case that function itself names) must not take the whole
    backend down with it: server/__main__.py's main loop only absorbs
    SQLite lock errors and crash-loops on anything else, which would also
    kill scans, notifications and the legacy UI's own API, not just cookie
    login. Caught and logged here instead - session.py's _require_secret()
    already fails loudly on every actual cookie-auth attempt afterward
    (by design: it never loads the secret on demand), so the only
    consequence is cookie login being unavailable, surfaced per-request
    rather than at startup.
    """
    try:
        auth_session.load_session_secret()
    except auth_session.SessionSecretError as e:
        mylog("none", [f"[api] CRITICAL: session signing secret failed to load - cookie login is unavailable until this is fixed: {e}"])
    configure_cors()


def configure_cors():
    """Apply the cross-origin policy to the Flask app.

    Called once from _configure_after_settings_ready(), not at import time:
    the settings table this reads lives on tmpfs and does not exist yet while
    this module is being imported, so an import-time read could never see a
    configured value. Nothing can reach the app before start_server() starts
    serving, so this is still strictly before the first request. Flask-CORS
    is configured once here, which is why changing the setting needs a restart.
    """
    global _cors_origins
    _cors_origins = _resolve_cors_origins()

    CORS(
        app,
        resources={r"/*": {"origins": _cors_origins}},
        supports_credentials=True,
        allow_headers=[
            "Authorization",
            "Content-Type",
            "Accept",
            "Origin",
            "X-Requested-With",
            "Mcp-Session-Id",
            "MCP-Protocol-Version",
            "Last-Event-ID",
            UI_CSRF_HEADER,
        ],
        expose_headers=[
            "Mcp-Session-Id",
            "MCP-Protocol-Version",
        ],
        methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"]
    )

# -------------------------------------------------------------------------------
# MCP bridge variables + helpers
# -------------------------------------------------------------------------------


def is_authorized():
    """Authorize a request via either the machine Bearer token or a session cookie.

    Precedence keys off which credential is actually *presented*, not on
    whether the cookie happens to be valid: an ``Authorization`` header, when
    present at all, is validated exactly as it always has been (including its
    alert on failure), so a machine caller is never affected by cookie state.
    The cookie branch runs only when no ``Authorization`` header was offered,
    and distinguishes a routine expiry (quiet) from a forged value (alerts).
    """
    # Allow OPTIONS requests (preflight) without auth
    if request.method == "OPTIONS":
        return True

    # use_cache=False: SETTINGS_SECONDARYCACHE (helper.py) only clears when some
    # other get_setting() call happens to notice table_settings.json's mtime
    # changed - nothing on this path does that, so a cached value never
    # re-validates on its own. Skipping it bounds staleness to conf.mySettings'
    # own refresh (the main loop's next importConfigs() cycle) instead of
    # potentially forever once this key has been read once.
    raw_token = get_setting_value("API_TOKEN", use_cache=False)
    raw_token_str = str(raw_token).strip() if raw_token is not None else ""
    if not raw_token_str or raw_token_str == "None":
        mylog("minimal", ["[api] CRITICAL: API_TOKEN is not configured. Access denied."])
        return False

    # Presence of the header - not whether its value happens to be valid - is
    # what decides the branch, so a machine caller's request never depends on
    # cookie state, and an explicitly supplied but wrong token is still
    # rejected and flagged rather than being overridden by a valid cookie.
    if "Authorization" in request.headers:
        # Only the Authorization header is trusted on general routes - a query-string
        # token is far more likely to end up in server/proxy access logs, browser
        # history, or a Referer header than a header value. The deliberate exception
        # (/mcp Streamable HTTP transport) calls check_mcp_auth() directly below.
        if not check_mcp_auth(min_token_len=1, allow_query_token=False):
            msg = "[api] Unauthorized access attempt - make sure your GRAPHQL_PORT and API_TOKEN settings are correct."
            write_notification(msg, "alert")
            mylog("verbose", [msg])
            return False
        return True

    result = auth_session.get_session_from_request(request)

    if result.status is SessionStatus.VALID:
        if not _is_allowed_browser_origin():
            # CORS permissiveness (supports_credentials=True + the default
            # CORS_ORIGINS=["*"]) controls response readability, not request
            # authorization - a same-site sibling origin on another port
            # still gets this cookie attached by the browser and can set the
            # fixed UI_CSRF_HEADER value itself, so this check is the real
            # authorization gate CORS was never meant to be.
            mylog("verbose", [f"[api] Cookie-authenticated request from a disallowed Origin ({sanitize_for_log(request.headers.get('Origin', ''))}). Access denied."])
            return False
        if not _has_ui_csrf_header():
            mylog("verbose", [f"[api] Cookie-authenticated request without the required {UI_CSRF_HEADER} header. Access denied."])
            return False
        # Not read anywhere yet - deliberately available on g for a future
        # multi-user/role story (same forward-compat reasoning as Principal's
        # own roles field) so that story can read an already-populated
        # request-scoped value instead of forcing every cookie-authenticated
        # route handler to re-derive it from the request.
        g.principal = result.principal
        return True

    if result.status is SessionStatus.EXPIRED:
        # A session ageing out is routine and expected - alerting here would
        # spam a notification on every background poll from an idle tab.
        mylog("verbose", ["[api] Session cookie has expired. Access denied."])
        return False

    msg = "[api] Unauthorized access attempt - make sure your GRAPHQL_PORT and API_TOKEN settings are correct."
    write_notification(msg, "alert")
    mylog("verbose", [msg])
    return False


@app.route('/mcp', methods=['GET', 'POST', 'DELETE', 'OPTIONS'])
def api_mcp_streamable_http():
    if not _is_allowed_mcp_origin(request.headers.get("Origin")):
        return jsonify({
            "jsonrpc": "2.0",
            "error": {"code": -32600, "message": "Forbidden: Origin not allowed"},
        }), 403
    if request.method != "OPTIONS" and not check_mcp_auth(require_bearer_encodable=True, allow_query_token=True):
        return jsonify({"success": False, "message": "ERROR: Not authorized", "error": "Forbidden"}), 403
    return mcp_streamable_http()


# -------------------------------------------------------------------
# Custom handler for 404 - Route not found
# -------------------------------------------------------------------
@app.before_request
def log_request_info():
    """Log details of every incoming request."""
    # Filter out noisy requests if needed, but user asked for drastic logging
    mylog("verbose", [f"[HTTP] {request.method} {request.path} from {request.remote_addr}"])
    # Filter sensitive headers before logging
    safe_headers = {k: v for k, v in request.headers.items() if k.lower() not in ('authorization', 'cookie', 'x-api-key')}
    mylog("debug", [f"[HTTP] Headers: {safe_headers}"])
    if request.method == "POST":
        # Avoid reading unbounded request bodies into memory before auth/size checks
        mylog("debug", [f"[HTTP] Body content_length: {request.content_length or 0} bytes"])


@app.errorhandler(404)
def not_found(error):
    # Get the requested path from the request object instead of error.description
    requested_url = request.path if request else "unknown"
    response = {
        "success": False,
        "error": "API route not found",
        "message": f"The requested URL {requested_url} was not found on the server.",
    }
    return jsonify(response), 404

# --------------------------
# GraphQL Endpoints
# --------------------------


# Endpoint used when accessed via browser
@app.route("/graphql", methods=["GET"])
def graphql_debug():
    # Handles GET requests
    return "NetAlertX GraphQL server running."


# Endpoint for GraphQL queries
@app.route("/graphql", methods=["POST"])
def graphql_endpoint():
    # Check for API token in headers
    if not is_authorized():
        msg = '[graphql_server] Unauthorized access attempt - make sure your GRAPHQL_PORT and API_TOKEN settings are correct.'
        mylog('verbose', [msg])
        return jsonify({"success": False, "message": msg, "error": "Forbidden"}), 403

    # Retrieve and log request data
    data = request.get_json()
    mylog("verbose", [f"[graphql_server] data: {data}"])

    # Execute the GraphQL query
    result = devicesSchema.execute(data.get("query"), variables=data.get("variables"))

    # Initialize response
    response = {}

    if result.errors:
        response["errors"] = [str(e) for e in result.errors]
    if result.data:
        response["data"] = result.data

    return jsonify(response)


# --------------------------
# Settings Endpoints
# --------------------------
@app.route("/settings/<setKey>", methods=["GET"])
@validate_request(
    operation_id="get_setting",
    summary="Get Setting",
    description="Retrieve the value of a specific setting by key.",
    path_params=[{
        "name": "setKey",
        "description": "Setting key",
        "schema": {"type": "string"}
    }],
    response_model=GetSettingResponse,
    tags=["settings"],
    auth_callable=is_authorized
)
def api_get_setting(setKey):
    value = get_setting_value(setKey)
    return jsonify({"success": True, "value": value})


# --------------------------
# Device Endpoints
# --------------------------
@app.route("/device/<mac>", methods=["GET"])
@validate_request(
    operation_id="get_device_info",
    summary="Get Device Info",
    description="Retrieve detailed information about a specific device by MAC address.",
    path_params=[{
        "name": "mac",
        "description": "Device MAC address (e.g., 00:11:22:33:44:55)",
        "schema": {"type": "string", "pattern": "^([0-9A-Fa-f]{2}[:-]){5}([0-9A-Fa-f]{2})$"}
    }],
    response_model=DeviceInfo,
    tags=["devices"],
    validation_error_code=400,
    auth_callable=is_authorized
)
def api_get_device(mac, payload=None):
    period = request.args.get("period", "")
    device_handler = DeviceInstance()
    device_data = device_handler.getDeviceData(mac, period)

    if device_data is None:
        return jsonify({"success": False, "message": "Device not found", "error": "Device not found"}), 404

    return jsonify(device_data)


@app.route("/device/<mac>", methods=["POST"])
@validate_request(
    operation_id="update_device",
    summary="Update Device",
    description="Update a device's fields or create a new one if createNew is set to True.",
    path_params=[{
        "name": "mac",
        "description": "Device MAC address",
        "schema": {"type": "string"}
    }],
    request_model=DeviceUpdateRequest,
    response_model=BaseResponse,
    tags=["devices"],
    auth_callable=is_authorized
)
def api_set_device(mac, payload=None):
    device_handler = DeviceInstance()
    # Use validated payload if provided, fall back to request.json for backward compatibility
    data = payload if payload is not None else request.json
    # Convert Pydantic model to dict if necessary
    if hasattr(data, "model_dump"):
        data = data.model_dump(exclude_unset=True)
    elif hasattr(data, "dict"):
        data = data.dict(exclude_unset=True)

    result = device_handler.setDeviceData(mac, data)
    return jsonify(result)


@app.route("/device/<mac>/delete", methods=["DELETE"])
@validate_request(
    operation_id="delete_device",
    summary="Delete Device",
    description="Delete a device by MAC address.",
    path_params=[{
        "name": "mac",
        "description": "Device MAC address",
        "schema": {"type": "string"}
    }],
    response_model=BaseResponse,
    tags=["devices"],
    auth_callable=is_authorized
)
def api_delete_device(mac, payload=None):
    device_handler = DeviceInstance()
    result = device_handler.deleteDeviceByMAC(mac)
    return jsonify(result)


@app.route("/device/<mac>/events/delete", methods=["DELETE"])
@validate_request(
    operation_id="delete_device_events",
    summary="Delete Device Events",
    description="Delete all events associated with a device.",
    path_params=[{
        "name": "mac",
        "description": "Device MAC address",
        "schema": {"type": "string"}
    }],
    response_model=BaseResponse,
    tags=["devices"],
    auth_callable=is_authorized
)
def api_delete_device_events(mac, payload=None):
    device_handler = DeviceInstance()
    result = device_handler.deleteDeviceEvents(mac)
    return jsonify(result)


@app.route("/device/<mac>/reset-props", methods=["POST"])
@validate_request(
    operation_id="reset_device_props",
    summary="Reset Device Props",
    description="Reset custom properties of a device.",
    path_params=[{
        "name": "mac",
        "description": "Device MAC address",
        "schema": {"type": "string"}
    }],
    response_model=BaseResponse,
    tags=["devices"],
    auth_callable=is_authorized
)
def api_reset_device_props(mac, payload=None):
    device_handler = DeviceInstance()
    result = device_handler.resetDeviceProps(mac)
    return jsonify(result)


@app.route("/device/copy", methods=["POST"])
@validate_request(
    operation_id="copy_device",
    summary="Copy Device Settings",
    description="Copy settings from one device MAC address to another.",
    request_model=CopyDeviceRequest,
    response_model=BaseResponse,
    tags=["devices"],
    auth_callable=is_authorized
)
def api_device_copy(payload=None):
    data = request.get_json() or {}
    mac_from = data.get("macFrom")
    mac_to = data.get("macTo")

    if not mac_from or not mac_to:
        return jsonify({"success": False, "message": "ERROR: Missing parameters", "error": "macFrom and macTo are required"}), 400

    device_handler = DeviceInstance()
    result = device_handler.copyDevice(mac_from, mac_to)
    return jsonify(result)


@app.route("/device/<mac>/update-column", methods=["POST"])
@validate_request(
    operation_id="update_device_column",
    summary="Update Device Column",
    description=(
        "Update a specific database column for a device. "
        "Use this to mark devices as favorites (columnName='devFavorite', columnValue=1). "
        "See `get_favorite_devices` to retrieve them."
    ),
    path_params=[{
        "name": "mac",
        "description": "Device MAC address",
        "schema": {"type": "string"}
    }],
    request_model=UpdateDeviceColumnRequest,
    response_model=BaseResponse,
    tags=["devices"],
    auth_callable=is_authorized
)
def api_device_update_column(mac, payload=None):
    data = request.get_json() or {}
    column_name = data.get("columnName")
    column_value = data.get("columnValue")

    # columnName is required, but columnValue can be empty string (e.g., for unassigning)
    if not column_name or "columnValue" not in data:
        return jsonify({"success": False, "message": "ERROR: Missing parameters", "error": "columnName and columnValue are required"}), 400

    device_handler = DeviceInstance()
    result = device_handler.updateDeviceColumn(mac, column_name, column_value)

    if not result.get("success"):
        return jsonify(result), 404

    return jsonify(result)


# --------------------------
# Field sources and locking
# --------------------------

@app.route("/device/<mac>/field/lock", methods=["POST"])
@validate_request(
    operation_id="lock_device_field",
    summary="Lock/Unlock Device Field",
    description="Lock a field to prevent plugin overwrites or unlock it to allow overwrites.",
    path_params=[{
        "name": "mac",
        "description": "Device MAC address",
        "schema": {"type": "string"}
    }],
    request_model=LockDeviceFieldRequest,
    response_model=BaseResponse,
    tags=["devices"],
    auth_callable=is_authorized
)
def api_device_field_lock(mac, payload=None):
    """Lock or unlock a device field by setting its source to LOCKED or USER."""
    data = request.get_json() or {}
    field_name = data.get("fieldName")
    should_lock = data.get("lock", False)

    if not field_name:
        return jsonify({"success": False, "error": "fieldName is required"}), 400

    device_handler = DeviceInstance()
    normalized_mac = normalize_mac(mac)

    try:
        if should_lock:
            result = device_handler.lockDeviceField(normalized_mac, field_name)
            action = "locked"
        else:
            result = device_handler.unlockDeviceField(normalized_mac, field_name)
            action = "unlocked"

        response = dict(result)
        response["fieldName"] = field_name
        response["locked"] = should_lock

        if response.get("success"):
            response.setdefault("message", f"Field {field_name} {action}")
            return jsonify(response)

        if "does not support" in response.get("error", ""):
            response["error"] = f"Field '{field_name}' cannot be {action}"
        return jsonify(response), 400
    except Exception as e:
        mylog("none", f"Error locking field {field_name} for {mac}: {str(e)}")
        return jsonify({"success": False, "error": str(e)}), 500


@app.route("/devices/fields/unlock", methods=["POST"])
@validate_request(
    operation_id="unlock_device_fields",
    summary="Unlock/Clear Device Fields",
    description=(
        "Unlock device fields (clear LOCKED/USER sources) or clear all sources. "
        "Can target one device or all devices, and one or multiple fields."
    ),
    request_model=UnlockDeviceFieldsRequest,
    response_model=BaseResponse,
    tags=["devices"],
    auth_callable=is_authorized
)
def api_device_fields_unlock(payload=None):
    """
    Unlock or clear fields for one device or all devices.
    """
    data = request.get_json() or {}

    mac = data.get("mac")
    fields = data.get("fields")
    if fields and not isinstance(fields, list):
        return jsonify({
            "success": False,
            "error": "fields must be a list of field names"
        }), 400

    clear_all = bool(data.get("clearAll", False))
    device_handler = DeviceInstance()

    # Call wrapper directly — it handles validation and normalization
    result = device_handler.unlockFields(mac=mac, fields=fields, clear_all=clear_all)
    return jsonify(result)

# --------------------------
# Devices Collections
# --------------------------

@app.route('/device/<mac>/set-alias', methods=['POST'])
@validate_request(
    operation_id="set_device_alias",
    summary="Set Device Alias",
    description="Set or update the display name/alias for a device.",
    path_params=[{
        "name": "mac",
        "description": "Device MAC address",
        "schema": {"type": "string"}
    }],
    request_model=SetDeviceAliasRequest,
    response_model=BaseResponse,
    tags=["devices"],
    auth_callable=is_authorized
)
def api_device_set_alias(mac, payload=None):
    """Set the device alias - convenience wrapper around updateDeviceColumn."""
    data = request.get_json() or {}
    alias = data.get('alias')
    if not alias:
        return jsonify({"success": False, "message": "ERROR: Missing parameters", "error": "alias is required"}), 400

    device_handler = DeviceInstance()
    result = device_handler.updateDeviceColumn(mac, 'devName', alias)

    if not result.get("success"):
        err = result.get("error") or result.get("message") or f"Failed to update alias for device {mac}"
        return jsonify({"success": False, "error": err})

    return jsonify(result)


@app.route('/device/open_ports', methods=['POST'])
@validate_request(
    operation_id="get_open_ports",
    summary="Get Open Ports",
    description="Retrieve open ports for a target IP or MAC address. Returns cached NMAP scan results. If no ports are found, run a scan first using `run_nmap_scan`.",
    request_model=OpenPortsRequest,
    response_model=OpenPortsResponse,
    tags=["nettools"],
    auth_callable=is_authorized,
    links={
        "RunNmapScan": {
            "operationId": "run_nmap_scan",
            "parameters": {
                "scan": "$response.body#/target",
                "mode": "fast"
            },
            "description": "Refresh the open ports data by running a new NMAP scan on this target."
        }
    }
)
def api_device_open_ports(payload=None):
    """Get stored NMAP open ports for a target IP or MAC."""
    data = request.get_json(silent=True) or {}
    target = data.get('target')
    if not target:
        return jsonify({"success": False, "error": "Target (IP or MAC) is required"}), 400

    device_handler = DeviceInstance()

    # Use DeviceInstance method to get stored open ports
    open_ports = device_handler.getOpenPorts(target)

    if not open_ports:
        return jsonify({"success": False, "error": f"No stored open ports for {target}. Run a scan with the 'run_nmap_scan' tool (or /nettools/nmap)."}), 404

    return jsonify({"success": True, "target": target, "open_ports": open_ports})


@app.route("/devices", methods=["GET"])
@validate_request(
    operation_id="get_all_devices",
    summary="Get All Devices",
    description="Retrieve a list of all devices in the system, ordered by devMac. Returns every device if limit is omitted.",
    request_model=DeviceListAllRequest,
    response_model=DeviceListWrapperResponse,
    query_params=[{
        "name": "limit",
        "in": "query",
        "required": False,
        "description": "Max devices to return",
        "schema": {"type": "integer", "minimum": 1, "maximum": 1000}
    }, {
        "name": "offset",
        "in": "query",
        "required": False,
        "description": "Number of devices to skip",
        "schema": {"type": "integer", "minimum": 0}
    }],
    tags=["devices"],
    auth_callable=is_authorized
)
def api_get_devices(payload: DeviceListAllRequest = None):
    limit = payload.limit if payload else request.args.get("limit", type=int)
    offset = payload.offset if payload else request.args.get("offset", type=int)
    device_handler = DeviceInstance()
    devices = device_handler.getAll_AsResponse(limit, offset)
    return jsonify({"success": True, "devices": devices})


@app.route("/devices", methods=["DELETE"])
@validate_request(
    operation_id="delete_devices",
    summary="Delete Devices (Bulk / All)",
    description=(
        "Delete devices by MAC address. Provide a list of MACs to delete specific devices, "
        "set confirm_delete_all=true with an empty macs list to delete ALL devices. "
        "Supports wildcard '*' matching."
    ),
    request_model=DeleteDevicesRequest,
    tags=["devices"],
    auth_callable=is_authorized
)
def api_devices_delete(payload: DeleteDevicesRequest = None):
    device_handler = DeviceInstance()

    macs = None if payload.confirm_delete_all else payload.macs

    return jsonify(device_handler.deleteDevices(macs))


@app.route("/devices/empty-macs", methods=["DELETE"])
@validate_request(
    operation_id="delete_empty_mac_devices",
    summary="Delete Devices with Empty MACs",
    description="Delete all devices that do not have a valid MAC address.",
    response_model=BaseResponse,
    tags=["devices"],
    auth_callable=is_authorized
)
def api_delete_all_empty_macs(payload=None):
    device_handler = DeviceInstance()
    return jsonify(device_handler.deleteAllWithEmptyMacs())


@app.route("/devices/unknown", methods=["DELETE"])
@validate_request(
    operation_id="delete_unknown_devices",
    summary="Delete Unknown Devices",
    description="Delete devices marked as unknown.",
    response_model=BaseResponse,
    tags=["devices"],
    auth_callable=is_authorized
)
def api_delete_unknown_devices(payload=None):
    device_handler = DeviceInstance()
    return jsonify(device_handler.deleteUnknownDevices())


@app.route("/devices/export", methods=["GET"])
@app.route("/devices/export/<format>", methods=["GET"])
@validate_request(
    operation_id="export_devices_all",
    summary="Export Devices",
    description="Export all devices in CSV or JSON format.",
    query_params=[{
        "name": "format",
        "description": "Export format: csv or json",
        "required": False,
        "schema": {"type": "string", "enum": ["csv", "json"], "default": "csv"}
    }],
    path_params=[{
        "name": "format",
        "description": "Export format: csv or json",
        "required": False,
        "schema": {"type": "string", "enum": ["csv", "json"]}
    }],
    response_model=DeviceExportResponse,
    tags=["devices"],
    auth_callable=is_authorized,
    response_content_types=["application/json", "text/csv"]
)
def api_export_devices(format=None, payload=None):
    export_format = (format or request.args.get("format", "csv")).lower()
    device_handler = DeviceInstance()
    result = device_handler.exportDevices(export_format)

    if "error" in result:
        return jsonify(result), 400

    if result["format"] == "json":
        return jsonify({"data": result["data"], "columns": result["columns"]})
    elif result["format"] == "csv":
        return Response(
            result["content"],
            mimetype="text/csv",
            headers={"Content-Disposition": "attachment; filename=devices.csv"},
        )


@app.route("/devices/import", methods=["POST"])
@validate_request(
    operation_id="import_devices",
    summary="Import Devices",
    description="Import devices from CSV or JSON content.",
    request_model=None,
    response_model=DeviceImportResponse,
    tags=["devices"],
    auth_callable=is_authorized,
    allow_multipart_payload=True
)
def api_import_csv(payload=None):
    device_handler = DeviceInstance()
    json_content = None
    file_storage = None

    if request.is_json and request.json.get("content"):
        json_content = request.json.get("content")
    else:
        file_storage = request.files.get("file")

    result = device_handler.importCSV(file_storage=file_storage, json_content=json_content)

    if not result.get("success"):
        return jsonify(result), 400

    return jsonify(result)


#: Serializes a workflows.json import's file write and its
#: manager.workflows assignment across concurrent requests (the Flask app
#: runs threaded=True) - without this, two overlapping imports could leave
#: the file holding one request's content while memory holds the other's,
#: since validating fully before writing only guarantees each request's own
#: write is atomic, not that two requests' writes and assignments can't
#: interleave with each other.
_workflows_import_lock = threading.Lock()


def _decode_uploaded_content(missing_data_label):
    """Extract uploaded text content from either a JSON `{"content": <base64>}`
    body or a multipart `file` field - the shared request shape
    `/config/app-conf/import` and `/config/workflows/import` both accept.
    Returns `(text, None)` on success, or `(None, (body, status))` with a
    ready-to-return Flask response otherwise. A JSON body that isn't an
    object, or whose `content` isn't a string, is rejected explicitly here
    rather than left to fail as an uncaught `AttributeError`/`TypeError`
    once passed to `.get()`/`base64.b64decode()`.
    """
    if request.is_json:
        body = request.json
        if not isinstance(body, dict):
            return None, (jsonify({"success": False, "error": "JSON body must be an object"}), 400)
        content = body.get("content")
        if content is not None:
            if not isinstance(content, str):
                return None, (jsonify({"success": False, "error": "'content' must be a string"}), 400)
            try:
                return base64.b64decode(content, validate=True).decode("utf-8"), None
            except (binascii.Error, ValueError, UnicodeDecodeError) as e:
                return None, (jsonify({"success": False, "error": f"Base64 decode failed: {e}"}), 400)

    file_storage = request.files.get("file")
    if not file_storage:
        return None, (jsonify({"success": False, "error": f"No {missing_data_label} data found"}), 400)
    try:
        return file_storage.read().decode("utf-8"), None
    except UnicodeDecodeError as e:
        return None, (jsonify({"success": False, "error": f"File read failed: {e}"}), 400)


def _workflow_execution_shape_error(workflow):
    """Validate the parts of a workflow entry process_event()/
    execute_workflow()/execute_actions() (server/workflows/manager.py)
    actually read, beyond validate_workflow_tokens()'s own trigger-token
    check - an entry that passes token validation can still crash the main
    loop on its next event otherwise. Returns an error string naming the
    problem, or None if the entry is safe to install.

    `enabled` must be a string if present at all -
    process_event()'s `workflow.get("enabled", "No").lower()` raises
    AttributeError on a JSON boolean (`true`/`false`), which is valid JSON
    but not the string "Yes"/"No" this engine has always expected - and
    that crash now reaches the main loop immediately on the next event,
    not just at the next restart. An empty object (the supported
    no-op/disabled-workflow shape) defaults to "No" and needs no further
    checks - including an empty `trigger` object, which process_event()
    never dereferences for a disabled workflow. Only once a workflow is
    actually enabled (`enabled` is "yes", case-insensitively) are the
    fields its own execution path dereferences directly required: `trigger`
    must be an object carrying `object_type`/`event_type` (`Trigger.__init__`,
    server/workflows/triggers.py, indexes both unconditionally - not just
    when the trigger actually matches an event - so a present-but-malformed
    trigger, e.g. `{}`, still KeyErrors on this workflow's very next event),
    `conditions` must be a list (execute_workflow()'s own requirement), and
    `actions` must be a list (execute_actions()'s own requirement).
    """
    enabled = workflow.get("enabled", "No")
    if not isinstance(enabled, str):
        return "'enabled' must be a string"

    if enabled.lower() != "yes":
        return None

    trigger = workflow.get("trigger")
    if not isinstance(trigger, dict):
        return "an enabled workflow must have a 'trigger' object"
    if not isinstance(trigger.get("object_type"), str) or not trigger.get("object_type"):
        return "an enabled workflow's trigger must have a non-empty 'object_type'"
    if not isinstance(trigger.get("event_type"), str) or not trigger.get("event_type"):
        return "an enabled workflow's trigger must have a non-empty 'event_type'"
    if not isinstance(workflow.get("conditions"), list):
        return "an enabled workflow must have a 'conditions' list"
    if not isinstance(workflow.get("actions"), list):
        return "an enabled workflow must have an 'actions' list"

    return None


@app.route("/config/app-conf/export", methods=["GET"])
@validate_request(
    operation_id="export_app_conf",
    summary="Export app.conf",
    description="Download the current app.conf for backup.",
    response_model=None,
    tags=["config"],
    auth_callable=is_authorized,
    response_content_types=["application/octet-stream"]
)
def api_export_app_conf(payload=None):
    """Return the current app.conf file's raw bytes as a downloadable
    attachment, for the config-backup feature."""
    return Response(
        export_app_conf(),
        mimetype="application/octet-stream",
        headers={"Content-Disposition": "attachment; filename=app.conf"},
    )


@app.route("/config/app-conf/import", methods=["POST"])
@validate_request(
    operation_id="import_app_conf",
    summary="Restore app.conf",
    description="Restore app.conf from a base64-encoded or uploaded backup, validated against the registered settings schema.",
    request_model=None,
    response_model=AppConfImportResponse,
    tags=["config"],
    auth_callable=is_authorized,
    allow_multipart_payload=True
)
def api_import_app_conf(payload=None):
    """Decode an uploaded app.conf backup and restore it via
    restore_app_conf(), rejecting the whole request with a 400 if the
    upload is malformed or fails schema validation."""
    uploaded_text, error = _decode_uploaded_content("app.conf")
    if error is not None:
        return error

    try:
        restore_app_conf(uploaded_text)
    except AppConfRestoreError as e:
        return jsonify({"success": False, "error": str(e)}), 400

    return jsonify({"success": True})


@app.route("/config/workflows/export", methods=["GET"])
@validate_request(
    operation_id="export_workflows",
    summary="Export Workflows",
    description="Download the current workflows.json content for backup.",
    response_model=None,
    tags=["config"],
    auth_callable=is_authorized,
    response_content_types=["application/json"]
)
def api_export_workflows(payload=None):
    """Return the live WorkflowManager's current workflow list as a
    downloadable JSON attachment, for the config-backup feature."""
    manager = conf.workflow_manager_instance
    if manager is None:
        return jsonify({"success": False, "error": "Workflow manager is not ready yet"}), 503
    # Downloaded as the bare list /config/workflows/import expects as its
    # own top-level value, not wrapped in a {"workflows": [...]} envelope -
    # a download-then-reimport of this exact response must round-trip.
    return Response(
        json.dumps(manager.workflows),
        mimetype="application/json",
        headers={"Content-Disposition": "attachment; filename=workflows.json"},
    )


@app.route("/config/workflows/import", methods=["POST"])
@validate_request(
    operation_id="import_workflows",
    summary="Restore Workflows",
    description="Restore workflows.json from a base64-encoded or uploaded backup, validating every entry's trigger tokens before writing anything.",
    request_model=None,
    response_model=WorkflowImportResponse,
    tags=["config"],
    auth_callable=is_authorized,
    allow_multipart_payload=True
)
def api_import_workflows(payload=None):
    """Decode an uploaded workflows.json backup, validate every entry's
    trigger tokens against the complete document before writing anything,
    then atomically publish it and update the live WorkflowManager's
    in-memory list directly from the already-validated data."""
    manager = conf.workflow_manager_instance
    if manager is None:
        return jsonify({"success": False, "error": "Workflow manager is not ready yet"}), 503

    raw_text, error = _decode_uploaded_content("workflows")
    if error is not None:
        return error

    try:
        parsed = json.loads(raw_text)
    except json.JSONDecodeError as e:
        return jsonify({"success": False, "error": f"Invalid JSON: {e}"}), 400

    if not isinstance(parsed, list):
        return jsonify({"success": False, "error": "workflows.json must be a list of workflow objects"}), 400

    # The complete document is validated before anything is written or
    # mutated - a problem in entry N must leave both the file and
    # manager.workflows completely unchanged, not a partial import.
    for index, workflow in enumerate(parsed):
        if not isinstance(workflow, dict):
            return jsonify({"success": False, "error": f"Entry {index} is not an object"}), 400
        if not manager.validate_workflow_tokens(workflow):
            name = workflow.get("name", "?")
            return jsonify({
                "success": False,
                "error": f"Entry {index} ('{name}') has an invalid trigger token"
            }), 400
        shape_error = _workflow_execution_shape_error(workflow)
        if shape_error is not None:
            name = workflow.get("name", "?")
            return jsonify({
                "success": False,
                "error": f"Entry {index} ('{name}'): {shape_error}"
            }), 400

    workflows_path = os.path.join(fullConfFolder, "workflows.json")
    with _workflows_import_lock:
        try:
            write_file_atomically(workflows_path, raw_text)
        except PublishedButNotSyncedError as e:
            # Unlike every other write_file_atomically() failure, this one
            # means the file on disk already holds the new content -
            # os.replace() itself succeeded, only the follow-up durability
            # fsync failed. manager.workflows must be reconciled to match
            # what's really on disk (still under this same lock, so a
            # concurrent request can't observe the file and memory
            # disagreeing), while still reporting the durability problem
            # rather than a plain success.
            manager.workflows = parsed
            return jsonify({
                "success": False,
                "error": f"Workflows were written but could not be synced to disk durably: {e}"
            }), 500
        # Assigned directly from the already-validated, already-parsed list
        # this request just checked - not by calling load_workflows() again
        # to re-read the file it just wrote, which would be a second,
        # redundant, independently-failable parse of the same data. Held
        # under the same lock as the write above so a concurrent request
        # can never observe the file holding one import's content while
        # manager.workflows holds a different one's.
        manager.workflows = parsed

    return jsonify({"success": True, "workflows": len(parsed)})


@app.route("/devices/totals", methods=["GET"])
@validate_request(
    operation_id="get_device_totals",
    summary="Get Device Totals (Deprecated)",
    description="Get device statistics including total count, online/offline counts, new devices, and archived devices. Deprecated: use /devices/totals/named instead.",
    response_model=DeviceTotalsResponse,
    tags=["devices"],
    auth_callable=is_authorized
)
def api_devices_totals(payload=None):
    device_handler = DeviceInstance()
    return jsonify(device_handler.getTotals())


@app.route("/devices/history/filters", methods=["GET"])
@validate_request(
    operation_id="get_device_history_filters",
    summary="Get Device History Filter Values",
    description="Return distinct changedBy and changedColumn values available in DevicesHistory. Optionally scope to a single device with ?devGUID=<guid>.",
    tags=["devices"],
    auth_callable=is_authorized
)
def api_devices_history_filters(payload=None):
    dev_guid = request.args.get("devGUID") or None
    filters = DevicesHistoryInstance().get_available_filter_values(devGUID=dev_guid)
    return jsonify({"success": True, "data": filters})


@app.route("/devices/totals/named", methods=["GET"])
@validate_request(
    operation_id="get_device_totals_named",
    summary="Get Named Device Totals",
    description="Get device statistics with named fields including total count, online/offline counts, new devices, and archived devices.",
    response_model=DeviceTotalsNamedResponse,
    tags=["devices"],
    auth_callable=is_authorized
)
def api_devices_totals_named(payload=None):
    device_handler = DeviceInstance()
    totals_list = device_handler.getTotals()
    # totals_list order: [devices, connected, favorites, new, down, archived]
    totals_dict = {
        "devices": totals_list[0] if len(totals_list) > 0 else 0,
        "connected": totals_list[1] if len(totals_list) > 1 else 0,
        "favorites": totals_list[2] if len(totals_list) > 2 else 0,
        "new": totals_list[3] if len(totals_list) > 3 else 0,
        "down": totals_list[4] if len(totals_list) > 4 else 0,
        "archived": totals_list[5] if len(totals_list) > 5 else 0
    }
    return jsonify({"success": True, "totals": totals_dict})


@app.route("/devices/by-status", methods=["GET", "POST"])
@validate_request(
    operation_id="list_devices_by_status_api",
    summary="List Devices by Status",
    description="List devices filtered by their online/offline status.",
    request_model=DeviceListRequest,
    response_model=DeviceListResponse,
    tags=["devices"],
    auth_callable=is_authorized,
    query_params=[{
        "name": "status",
        "in": "query",
        "required": False,
        "description": "Filter devices by status",
        "schema": {"type": "string", "enum": [
            "connected", "down", "favorites", "new", "archived", "all", "my",
            "offline"
        ]}
    }, {
        "name": "limit",
        "in": "query",
        "required": False,
        "description": "Max devices to return",
        "schema": {"type": "integer", "minimum": 1, "maximum": 1000}
    }, {
        "name": "offset",
        "in": "query",
        "required": False,
        "description": "Number of devices to skip",
        "schema": {"type": "integer", "minimum": 0}
    }],
    links={
        "GetOpenPorts": {
            "operationId": "get_open_ports",
            "parameters": {
                "target": "$response.body#/0/devLastIP"
            },
            "description": "The `target` parameter for `get_open_ports` requires an IP address. Use the `devLastIP` from the first device in the list."
        },
        "WakeOnLan": {
            "operationId": "wake_on_lan",
            "parameters": {
                "devMac": "$response.body#/0/devMac"
            },
            "description": "The `devMac` parameter for `wake_on_lan` requires a MAC address. Use the `devMac` from the first device in the list."
        },
        "UpdateDevice": {
            "operationId": "update_device",
            "parameters": {
                "mac": "$response.body#/0/devMac"
            },
            "description": "The `mac` parameter for `update_device` is a path parameter. Use the `devMac` from the first device in the list."
        }
    }
)
def api_devices_by_status(payload: DeviceListRequest = None):
    status = payload.status if payload else request.args.get("status")
    limit = payload.limit if payload else request.args.get("limit", type=int)
    offset = payload.offset if payload else request.args.get("offset", type=int)
    device_handler = DeviceInstance()
    return jsonify(device_handler.getByStatus(status, limit, offset))


@app.route('/devices/search', methods=['POST'])
@validate_request(
    operation_id="search_devices_api",
    summary="Search Devices",
    description="Search for devices based on various criteria like name, IP, MAC, or vendor. Use this to find MAC addresses for other tools.",
    request_model=DeviceSearchRequest,
    response_model=DeviceSearchResponse,
    tags=["devices"],
    auth_callable=is_authorized,
    links={
        "GetOpenPorts": {
            "operationId": "get_open_ports",
            "parameters": {
                "target": "$response.body#/devices/0/devLastIP"
            },
            "description": "The `target` parameter for `get_open_ports` requires an IP address. Use the `devLastIP` from the first device in the search results."
        },
        "WakeOnLan": {
            "operationId": "wake_on_lan",
            "parameters": {
                "devMac": "$response.body#/devices/0/devMac"
            },
            "description": "The `devMac` parameter for `wake_on_lan` requires a MAC address. Use the `devMac` from the first device in the search results."
        },
        "NmapScan": {
            "operationId": "run_nmap_scan",
            "parameters": {
                "scan": "$response.body#/devices/0/devLastIP"
            },
            "description": "The `scan` parameter for `run_nmap_scan` requires an IP or range. Use the `devLastIP` from the first device in the search results."
        },
        "UpdateDevice": {
            "operationId": "update_device",
            "parameters": {
                "mac": "$response.body#/devices/0/devMac"
            },
            "description": "The `mac` parameter for `update_device` is a path parameter. Use the `devMac` from the first device in the search results."
        }
    }
)
def api_devices_search(payload=None):
    """Device search: accepts 'query' and an optional 'limit' in JSON and maps to device info/search."""
    data = request.get_json(silent=True) or {}
    query = data.get('query')
    limit = payload.limit if payload else data.get('limit')

    if not query:
        return jsonify({"success": False, "message": "Missing 'query' parameter", "error": "Missing query"}), 400

    device_handler = DeviceInstance()

    if is_mac(query):

        device_data = device_handler.getDeviceData(query)
        if device_data:
            return jsonify({"success": True, "devices": [device_data]})
        else:
            return jsonify({"success": False, "message": "Device not found", "error": "Device not found"}), 404

    matches = device_handler.search(query, limit)

    if not matches:
        return jsonify({"success": False, "message": "No devices found", "error": "No devices found"}), 404

    return jsonify({"success": True, "devices": matches})


@app.route('/devices/latest', methods=['GET'])
@validate_request(
    operation_id="get_latest_device",
    summary="Get Latest Device",
    description="Get information about the most recently seen/discovered device.",
    response_model=DeviceListResponse,
    tags=["devices"],
    auth_callable=is_authorized
)
def api_devices_latest(payload=None):
    """Get latest device (most recent) - maps to DeviceInstance.getLatest()."""
    device_handler = DeviceInstance()

    latest = device_handler.getLatest()

    if not latest:
        return jsonify({"success": False, "message": "No devices found", "error": "No devices found"}), 404
    return jsonify([latest])


@app.route('/devices/favorite', methods=['GET'])
@validate_request(
    operation_id="get_favorite_devices",
    summary="Get Favorite Devices",
    description="Get list of devices marked as favorites. Use `update_device_column` with 'devFavorite' to add devices.",
    response_model=DeviceListResponse,
    tags=["devices"],
    auth_callable=is_authorized
)
def api_devices_favorite(payload=None):
    """Get favorite devices - maps to DeviceInstance.getFavorite()."""
    device_handler = DeviceInstance()

    favorite = device_handler.getFavorite()

    if not favorite:
        return jsonify({"success": False, "message": "No devices found", "error": "No favorite devices found. Mark devices using `update_device_column`."}), 404
    return jsonify(favorite)


@app.route('/devices/network/topology', methods=['GET'])
@validate_request(
    operation_id="get_network_topology",
    summary="Get Network Topology",
    description="Retrieve the network topology information showing device connections and network structure.",
    response_model=NetworkTopologyResponse,
    tags=["devices"],
    auth_callable=is_authorized
)
def api_devices_network_topology(payload=None):
    """Network topology mapping."""
    device_handler = DeviceInstance()

    result = device_handler.getNetworkTopology()

    return jsonify(result)


# --------------------------
# Net tools
# --------------------------
@app.route("/nettools/wakeonlan", methods=["POST"])
@validate_request(
    operation_id="wake_on_lan",
    summary="Wake-on-LAN",
    description="Send a Wake-on-LAN magic packet to wake up a device.",
    request_model=WakeOnLanRequest,
    response_model=WakeOnLanResponse,
    tags=["nettools"],
    auth_callable=is_authorized
)
def api_wakeonlan(payload=None):
    if payload:
        mac = payload.mac
        ip = payload.devLastIP
    else:
        data = request.get_json(silent=True) or {}
        mac = data.get("mac") or data.get("devMac")
        ip = data.get("devLastIP") or data.get('ip')

    if not mac and ip:

        device_handler = DeviceInstance()

        dev = device_handler.getByIP(ip)

        if not dev or not dev.get('devMac'):
            return jsonify({"success": False, "message": "ERROR: Device not found", "error": "MAC not resolved"}), 404
        mac = dev.get('devMac')

    # Validate that we have a valid MAC address
    if not mac:
        return jsonify({"success": False, "message": "ERROR: Missing device MAC or IP", "error": "Bad Request"}), 400

    return wakeonlan(mac)


@app.route("/nettools/traceroute", methods=["POST"])
@validate_request(
    operation_id="perform_traceroute",
    summary="Traceroute",
    description="Perform a traceroute to a target IP address.",
    request_model=TracerouteRequest,
    response_model=TracerouteResponse,
    tags=["nettools"],
    auth_callable=is_authorized
)
def api_traceroute(payload: TracerouteRequest = None):
    if payload:
        ip = payload.devLastIP
    else:
        data = request.get_json(silent=True) or {}
        ip = data.get("devLastIP")
    return traceroute(ip)


@app.route("/nettools/speedtest", methods=["GET"])
@validate_request(
    operation_id="run_speedtest",
    summary="Speedtest",
    description="Run a network speed test.",
    response_model=BaseResponse,
    tags=["nettools"],
    auth_callable=is_authorized
)
def api_speedtest(payload=None):
    return speedtest()


@app.route("/nettools/nslookup", methods=["POST"])
@validate_request(
    operation_id="run_nslookup",
    summary="NS Lookup",
    description="Perform an NS lookup for a given IP.",
    request_model=NslookupRequest,
    response_model=NslookupResponse,
    tags=["nettools"],
    auth_callable=is_authorized
)
def api_nslookup(payload: NslookupRequest = None):
    """
    API endpoint to handle nslookup requests.
    Expects JSON with 'devLastIP'.
    """
    json_data = request.get_json(silent=True) or {}
    ip = payload.devLastIP if payload else json_data.get("devLastIP")
    return nslookup(ip)


@app.route("/nettools/nmap", methods=["POST"])
@validate_request(
    operation_id="run_nmap_scan",
    summary="NMAP Scan",
    description="Perform an NMAP scan on a target IP to identify open ports. This data is used by `get_open_ports`.",
    request_model=NmapScanRequest,
    response_model=NmapScanResponse,
    tags=["nettools"],
    auth_callable=is_authorized,
    links={
        "GetOpenPorts": {
            "operationId": "get_open_ports",
            "parameters": {
                "target": "$response.body#/ip"
            },
            "description": "View the open ports discovered by this scan."
        }
    }
)
def api_nmap(payload: NmapScanRequest = None):
    """
    API endpoint to handle nmap scan requests.
    Expects JSON with 'scan' (IP address) and 'mode' (scan mode).
    """
    if payload:
        ip = payload.scan
        mode = payload.mode
    else:
        data = request.get_json(silent=True) or {}
        ip = data.get("scan")
        mode = data.get("mode")

    return nmap_scan(ip, mode)


@app.route("/nettools/internetinfo", methods=["GET"])
@validate_request(
    operation_id="get_internet_info",
    summary="Internet Info",
    description="Get details about the current internet connection.",
    response_model=InternetInfoResponse,
    tags=["nettools"],
    auth_callable=is_authorized
)
def api_internet_info(payload=None):
    return internet_info()


@app.route("/nettools/interfaces", methods=["GET"])
@validate_request(
    operation_id="get_network_interfaces",
    summary="Network Interfaces",
    description="Get details about the system network interfaces.",
    response_model=NetworkInterfacesResponse,
    tags=["nettools"],
    auth_callable=is_authorized
)
def api_network_interfaces(payload=None):
    return network_interfaces()


@app.route("/nettools/trigger-scan", methods=["GET", "POST"])
@validate_request(
    operation_id="trigger_network_scan",
    summary="Trigger Network Scan",
    description="Trigger a network scan to discover devices. Specify scan type matching an enabled plugin.",
    request_model=TriggerScanRequest,
    response_model=BaseResponse,
    tags=["nettools"],
    validation_error_code=400,
    auth_callable=is_authorized
)
def api_trigger_scan(payload=None):
    # Check POST body first, then GET args
    if request.method == "POST":
        # Payload is validated by request_model if provided
        data = request.get_json(silent=True) or {}
        scan_type = data.get("type", "ARPSCAN")
    else:
        scan_type = request.args.get("type", "ARPSCAN")

    # Validate scan type
    loaded_plugins = get_setting_value('LOADED_PLUGINS')
    if scan_type not in loaded_plugins:
        return jsonify({"success": False, "error": f"Invalid scan type. Must be one of: {', '.join(loaded_plugins)}"}), 400

    queue = UserEventsQueueInstance()
    action = f"run|{scan_type}"
    queue.add_event(action)

    return jsonify({"success": True, "message": f"Scan triggered for type: {scan_type}"}), 200


@app.route("/scan/pause", methods=["POST"])
@validate_request(
    operation_id="pause_scan_scheduler",
    summary="Pause Scan Scheduler",
    description="Pause the automatic scheduled scan loop for a number of minutes. "
                 "Manually-triggered scans (e.g. /nettools/trigger-scan) are not affected.",
    request_model=PauseScanRequest,
    response_model=PauseScanResponse,
    tags=["nettools"],
    validation_error_code=400,
    auth_callable=is_authorized
)
def api_pause_scan(payload=None):
    minutes = payload.minutes

    pause_until = (timeNowUTC(as_string=False) + timedelta(minutes=minutes)).replace(microsecond=0).isoformat()

    updateState(f"Process: Paused for {minutes} min", pause_until=pause_until)

    return jsonify({"success": True, "message": f"Scans paused for {minutes} minutes", "pause_until": pause_until}), 200


@app.route("/scan/resume", methods=["POST"])
@validate_request(
    operation_id="resume_scan_scheduler",
    summary="Resume Scan Scheduler",
    description="Clear any active scan pause and resume the automatic scan scheduler. Idempotent — "
                 "succeeds even if scans were not paused.",
    response_model=ResumeScanResponse,
    tags=["nettools"],
    auth_callable=is_authorized
)
def api_resume_scan(payload=None):
    updateState("Process: Idle", pause_until="")

    return jsonify({"success": True, "message": "Scans resumed", "pause_until": ""}), 200


# def trigger_scan(scan_type):
#     """Trigger a network scan by adding it to the execution queue."""
#     if scan_type not in ["ARPSCAN", "NMAPDEV", "NMAP"]:
#         return {"success": False, "message": f"Invalid scan type: {scan_type}"}
#
#     queue = UserEventsQueueInstance()
#     res = queue.add_event("run|" + scan_type)
#
#     # Handle mocks in tests that don't return a tuple
#     if isinstance(res, tuple) and len(res) == 2:
#         success, message = res
#     else:
#         success = True
#         message = f"Action \"run|{scan_type}\" added to the execution queue."
#
#     return {"success": success, "message": message, "scan_type": scan_type}


# --------------------------
# MCP Server
# --------------------------
@app.route('/openapi.json', methods=['GET'])
def serve_openapi_spec():
    # Allow unauthenticated access to the spec itself so Swagger UI can load.
    # The actual API endpoints remain protected.
    return openapi_spec()


@app.route('/docs')
def api_docs():
    """Serve Swagger UI for API documentation."""
    # We don't require auth for the UI shell, but the openapi.json fetch
    # will still need the token if accessed directly, or we can allow public access to docs.
    # For now, let's allow public access to the UI shell.
    # The user can enter the Bearer token in the "Authorize" button if needed,
    # or we can auto-inject it if they are already logged in (advanced).

    # We need to serve the static HTML file we created.
    import os
    from flask import send_from_directory

    # Assuming swagger.html is in the openapi directory
    api_server_dir = os.path.dirname(os.path.realpath(__file__))
    openapi_dir = os.path.join(api_server_dir, 'openapi')
    return send_from_directory(openapi_dir, 'swagger.html')


@app.route('/')
def index_redirect():
    """Redirect root to API documentation."""
    return redirect(url_for('api_docs'))

# --------------------------
# DB query
# --------------------------
@app.route("/dbquery/read", methods=["POST"])
@validate_request(
    operation_id="dbquery_read",
    summary="DB Query Read",
    description="Execute a RAW SQL read query.",
    request_model=DbQueryRequest,
    response_model=DbQueryResponse,
    tags=["dbquery"],
    auth_callable=is_authorized
)
def dbquery_read(payload=None):
    data = request.get_json() or {}
    raw_sql_b64 = data.get("rawSql")

    if not raw_sql_b64:
        return jsonify({"success": False, "message": "ERROR: Missing parameters", "error": "rawSql is required"}), 400

    return read_query(raw_sql_b64)


@app.route("/dbquery/write", methods=["POST"])
@validate_request(
    operation_id="dbquery_write",
    summary="DB Query Write",
    description="Execute a RAW SQL write query.",
    request_model=DbQueryRequest,
    response_model=BaseResponse,
    tags=["dbquery"],
    auth_callable=is_authorized
)
def dbquery_write(payload=None):
    data = request.get_json() or {}
    raw_sql_b64 = data.get("rawSql")
    if not raw_sql_b64:

        return jsonify({"success": False, "message": "ERROR: Missing parameters", "error": "rawSql is required"}), 400

    return write_query(raw_sql_b64)


@app.route("/dbquery/update", methods=["POST"])
@validate_request(
    operation_id="dbquery_update",
    summary="DB Query Update",
    description="Execute a DB update query.",
    request_model=DbQueryUpdateRequest,
    response_model=BaseResponse,
    tags=["dbquery"],
    auth_callable=is_authorized
)
def dbquery_update(payload=None):
    data = request.get_json() or {}
    required = ["columnName", "id", "dbtable", "columns", "values"]
    if not all(data.get(k) for k in required):
        return jsonify(
            {
                "success": False,
                "message": "ERROR: Missing parameters",
                "error": "Missing required 'columnName', 'id', 'dbtable', 'columns', or 'values' query parameter"
            }
        ), 400

    return update_query(
        column_name=data["columnName"],
        ids=data["id"],
        dbtable=data["dbtable"],
        columns=data["columns"],
        values=data["values"],
    )


@app.route("/dbquery/delete", methods=["POST"])
@validate_request(
    operation_id="dbquery_delete",
    summary="DB Query Delete",
    description="Execute a DB delete query.",
    request_model=DbQueryDeleteRequest,
    response_model=BaseResponse,
    tags=["dbquery"],
    auth_callable=is_authorized
)
def dbquery_delete(payload=None):
    data = request.get_json() or {}
    required = ["columnName", "id", "dbtable"]
    if not all(k in data and data[k] for k in required):
        return jsonify({
            "success": False,
            "message": "ERROR: Missing parameters",
            "error": "Missing required 'columnName', 'id', or 'dbtable' query parameter"
        }), 400

    dbtable = data["dbtable"]
    column_name = data["columnName"]
    ids = data["id"]

    # Ensure ids is a list
    if not isinstance(ids, list):
        ids = [ids]

    return delete_query(column_name, ids, dbtable)


# --------------------------
# Online history
# --------------------------


@app.route("/history", methods=["DELETE"])
@validate_request(
    operation_id="delete_online_history",
    summary="Delete Online History",
    description="Delete all online history records.",
    response_model=BaseResponse,
    tags=["logs"],
    auth_callable=is_authorized
)
def api_delete_online_history(payload=None):
    return delete_online_history()


# --------------------------
# Logs
# --------------------------

@app.route("/logs", methods=["DELETE"])
@validate_request(
    operation_id="clean_log",
    summary="Clean Log",
    description="Clean or truncate a specified log file.",
    query_params=[{
        "name": "file",
        "description": "Log file name",
        "required": True,
        "schema": {"type": "string"}
    }],
    response_model=BaseResponse,
    tags=["logs"],
    auth_callable=is_authorized
)
def api_clean_log(payload=None):
    file = request.args.get("file")
    if not file:

        return jsonify({"success": False, "message": "ERROR: Missing parameters", "error": "Missing 'file' query parameter"}), 400

    return clean_log(file)


@app.route("/logs/add-to-execution-queue", methods=["POST"])
@validate_request(
    operation_id="add_to_execution_queue",
    summary="Add to Execution Queue",
    description="Add an action to the system execution queue.",
    request_model=AddToQueueRequest,
    response_model=BaseResponse,
    tags=["logs"],
    validation_error_code=400,
    auth_callable=is_authorized
)
def api_add_to_execution_queue(payload=None):
    queue = UserEventsQueueInstance()

    # Get JSON payload safely
    data = request.get_json(silent=True) or {}
    action = data.get("action")

    if not action:
        return jsonify({
            "success": False, "message": "ERROR: Missing parameters", "error": "Missing required 'action' field in JSON body"}), 400

    success, message = queue.add_event(action)
    status_code = 200 if success else 400

    response = {"success": success, "message": message}
    if not success:
        response["error"] = "ERROR"

    return jsonify(response), status_code


# --------------------------
# Device Events
# --------------------------
@app.route("/events/create/<mac>", methods=["POST"])
@validate_request(
    operation_id="create_device_event",
    summary="Create Event",
    description="Manually create an event for a device.",
    path_params=[{
        "name": "mac",
        "description": "Device MAC address",
        "schema": {"type": "string", "pattern": "^([0-9A-Fa-f]{2}[:-]){5}([0-9A-Fa-f]{2})$"}
    }],
    request_model=CreateEventRequest,
    response_model=BaseResponse,
    tags=["events"],
    auth_callable=is_authorized
)
def api_create_event(mac, payload=None):
    data = request.json or {}
    ip = data.get("ip", "0.0.0.0")
    event_type = data.get("event_type", "Device Down")
    additional_info = data.get("additional_info", "")
    pending_alert = data.get("pending_alert", 1)
    event_time = data.get("event_time", None)

    event_handler = EventInstance()
    result = event_handler.createEvent(mac, ip, event_type, additional_info, pending_alert, event_time)

    return jsonify(result)


@app.route("/events/<mac>", methods=["DELETE"])
@validate_request(
    operation_id="delete_events",
    summary="Delete Events",
    description="Delete events by device MAC address or older than a specified number of days.",
    path_params=[{
        "name": "mac",
        "description": "Device MAC address or number of days",
        "schema": {
            "oneOf": [
                {
                    "type": "integer",
                    "description": "Number of days (e.g., 30) to delete events older than this value."
                },
                {
                    "type": "string",
                    "pattern": "^([0-9A-Fa-f]{2}[:-]){5}([0-9A-Fa-f]{2})$",
                    "description": "Device MAC address to delete all events for a specific device."
                }
            ]
        }
    }],
    response_model=BaseResponse,
    tags=["events"],
    auth_callable=is_authorized
)
def api_events_by_mac(mac, payload=None):
    """Delete events for a specific device MAC; string converter keeps this distinct from /events/<int:days>."""
    device_handler = DeviceInstance()

    result = device_handler.deleteDeviceEvents(mac)
    return jsonify(result)


@app.route("/events", methods=["DELETE"])
@validate_request(
    operation_id="delete_all_events",
    summary="Delete All Events",
    description="Delete all events in the system.",
    response_model=BaseResponse,
    tags=["events"],
    auth_callable=is_authorized
)
def api_delete_all_events(payload=None):
    event_handler = EventInstance()
    result = event_handler.deleteAllEvents()
    return jsonify(result)


@app.route("/events", methods=["GET"])
@validate_request(
    operation_id="get_all_events",
    summary="Get Events",
    description="Retrieve a list of events, optionally filtered by MAC, ordered by eveDateTime descending. Returns every matching record if limit is omitted.",
    request_model=EventListRequest,
    query_params=[{
        "name": "mac",
        "description": "Filter by Device MAC",
        "required": False,
        "schema": {"type": "string"}
    }, {
        "name": "limit",
        "in": "query",
        "required": False,
        "description": "Max events to return",
        "schema": {"type": "integer", "minimum": 1, "maximum": 1000}
    }, {
        "name": "offset",
        "in": "query",
        "required": False,
        "description": "Number of events to skip",
        "schema": {"type": "integer", "minimum": 0}
    }],
    response_model=BaseResponse,
    tags=["events"],
    auth_callable=is_authorized
)
def api_get_events(payload: EventListRequest = None):
    try:
        mac = payload.mac if payload else request.args.get("mac")
        limit = payload.limit if payload else request.args.get("limit", type=int)
        offset = payload.offset if payload else request.args.get("offset", type=int)
        event_handler = EventInstance()
        events = event_handler.getEvents(mac, limit, offset)
        return jsonify({"success": True, "count": len(events), "events": events})
    except (ValueError, RuntimeError) as e:
        mylog("verbose", [f"[api_get_events] Error: {e}"])
        return jsonify({"success": False, "message": str(e), "error": "Internal Server Error"}), 500


@app.route("/events/<int:days>", methods=["DELETE"])
@validate_request(
    operation_id="delete_old_events",
    summary="Delete Old Events",
    description="Delete events older than a specified number of days.",
    path_params=[{
        "name": "days",
        "description": "Number of days",
        "schema": {"type": "integer"}
    }],
    response_model=BaseResponse,
    tags=["events"],
    auth_callable=is_authorized,
    exclude_from_spec=True
)
def api_delete_old_events(days: int, payload=None):
    """
    Delete events older than <days> days.
    Example: DELETE /events/30
    """
    event_handler = EventInstance()
    result = event_handler.deleteEventsOlderThan(days)
    return jsonify(result)


@app.route("/sessions/totals", methods=["GET"])
@validate_request(
    operation_id="get_events_totals",
    summary="Get Events Totals (Deprecated)",
    description="Retrieve event totals for a specified period. Deprecated: use /sessions/totals/named instead.",
    query_params=[{
        "name": "period",
        "description": "Time period (e.g., '7 days')",
        "required": False,
        "schema": {"type": "string", "default": "7 days"}
    }],
    tags=["events"],
    auth_callable=is_authorized
)
def api_get_events_totals(payload=None):
    period = request.args.get("period", "7 days")
    event_handler = EventInstance()
    totals = event_handler.getEventsTotals(period)
    return jsonify(totals)


@app.route("/sessions/totals/named", methods=["GET"])
@validate_request(
    operation_id="get_events_totals_named",
    summary="Get Named Event Totals",
    description="Retrieve event/session totals with named fields for a specified period.",
    query_params=[{
        "name": "period",
        "description": "Time period (e.g., '7 days')",
        "required": False,
        "schema": {"type": "string", "default": "7 days"}
    }],
    response_model=EventsTotalsNamedResponse,
    tags=["events"],
    auth_callable=is_authorized
)
def api_get_events_totals_named(payload=None):
    period = request.args.get("period", "7 days")
    event_handler = EventInstance()
    totals = event_handler.getEventsTotals(period)
    # totals order: [all_events, sessions, missing, voided, new, down]
    totals_dict = {
        "total": totals[0] if len(totals) > 0 else 0,
        "sessions": totals[1] if len(totals) > 1 else 0,
        "missing": totals[2] if len(totals) > 2 else 0,
        "voided": totals[3] if len(totals) > 3 else 0,
        "new": totals[4] if len(totals) > 4 else 0,
        "down": totals[5] if len(totals) > 5 else 0
    }
    return jsonify({"success": True, "totals": totals_dict})


@app.route('/events/recent', methods=['GET', 'POST'])
@validate_request(
    operation_id="get_recent_events",
    summary="Get Recent Events",
    description="Get recent events from the system.",
    request_model=RecentEventsRequest,
    auth_callable=is_authorized
)
def api_events_default_24h(payload=None):
    hours = 24
    fields_set = getattr(payload, "model_fields_set", set()) if payload is not None else set()
    if payload is not None and "hours" in fields_set and payload.hours is not None:
        hours = payload.hours
    elif request.args:
        try:
            hours = int(request.args.get("hours", 24))
        except (ValueError, TypeError):
            hours = 24

    return api_events_recent(hours)


@app.route('/events/last', methods=['GET', 'POST'])
@validate_request(
    operation_id="get_last_events",
    summary="Get Last Events",
    description="Retrieve the last 10 events from the system.",
    response_model=LastEventsResponse,
    tags=["events"],
    auth_callable=is_authorized
)
def get_last_events(payload=None):
    # Create fresh DB instance for this thread
    event_handler = EventInstance()

    events = event_handler.get_last_n(10)
    return jsonify({"success": True, "count": len(events), "events": events}), 200


@app.route('/events/<int:hours>', methods=['GET'])
@validate_request(
    operation_id="get_events_by_hours",
    summary="Get Events by Hours",
    description="Return events from the last <hours> hours using EventInstance.",
    path_params=[{
        "name": "hours",
        "description": "Number of hours",
        "schema": {"type": "integer"}
    }],
    response_model=RecentEventsResponse,
    tags=["events"],
    auth_callable=is_authorized
)
def api_events_recent(hours, payload=None):
    """Return events from the last <hours> hours using EventInstance."""

    # Validate hours input
    if hours <= 0:
        return jsonify({"success": False, "error": "Hours must be > 0"}), 400
    try:
        # Create fresh DB instance for this thread
        event_handler = EventInstance()

        events = event_handler.get_by_hours(hours)

        return jsonify({"success": True, "hours": hours, "count": len(events), "events": events}), 200

    except Exception as ex:
        mylog("verbose", [f"[api_events_recent] Unexpected error: {type(ex).__name__}: {ex}"])
        return jsonify({"success": False, "error": "Internal server error", "message": "An unexpected error occurred"}), 500

# --------------------------
# Sessions
# --------------------------


@app.route("/sessions/create", methods=["POST"])
@validate_request(
    operation_id="create_session",
    summary="Create Session",
    description="Manually create a device session.",
    request_model=CreateSessionRequest,
    response_model=BaseResponse,
    tags=["sessions"],
    auth_callable=is_authorized
)
def api_create_session(payload=None):
    data = request.json
    mac = data.get("mac")
    ip = data.get("ip")
    start_time = data.get("start_time")
    end_time = data.get("end_time")
    event_type_conn = data.get("event_type_conn", "Connected")
    event_type_disc = data.get("event_type_disc", "Disconnected")

    if not mac or not ip or not start_time:
        return jsonify({"success": False, "message": "ERROR: Missing parameters", "error": "Missing required 'mac', 'ip', or 'start_time' query parameter"}), 400

    return create_session(
        mac, ip, start_time, end_time, event_type_conn, event_type_disc
    )


@app.route("/sessions/delete", methods=["DELETE"])
@validate_request(
    operation_id="delete_session",
    summary="Delete Session",
    description="Delete sessions for a specific device MAC address.",
    request_model=DeleteSessionRequest,
    response_model=BaseResponse,
    tags=["sessions"],
    auth_callable=is_authorized
)
def api_delete_session(payload=None):
    mac = request.json.get("mac") if request.is_json else None
    if not mac:
        return jsonify({"success": False, "message": "ERROR: Missing parameters", "error": "Missing 'mac' query parameter"}), 400

    return delete_session(mac)


@app.route("/sessions/list", methods=["GET"])
@validate_request(
    operation_id="get_sessions",
    summary="Get Sessions",
    description="Retrieve a list of device sessions.",
    query_params=[
        {"name": "mac", "description": "Filter by MAC", "required": False, "schema": {"type": "string"}},
        {"name": "start_date", "description": "Start date filter", "required": False, "schema": {"type": "string"}},
        {"name": "end_date", "description": "End date filter", "required": False, "schema": {"type": "string"}}
    ],
    tags=["sessions"],
    auth_callable=is_authorized
)
def api_get_sessions(payload=None):
    mac = request.args.get("mac")
    start_date = request.args.get("start_date")
    end_date = request.args.get("end_date")

    return get_sessions(mac, start_date, end_date)


@app.route("/sessions/calendar", methods=["GET"])
@validate_request(
    operation_id="get_sessions_calendar",
    summary="Get Sessions Calendar",
    description="Retrieve session calendar data.",
    query_params=[
        {"name": "start", "description": "Start date", "required": False, "schema": {"type": "string"}},
        {"name": "end", "description": "End date", "required": False, "schema": {"type": "string"}},
        {"name": "mac", "description": "Filter by MAC", "required": False, "schema": {"type": "string"}}
    ],
    tags=["sessions"],
    auth_callable=is_authorized
)
def api_get_sessions_calendar(payload=None):
    # Query params: /sessions/calendar?start=2025-08-01&end=2025-08-21
    start_date = request.args.get("start")
    end_date = request.args.get("end")
    mac = request.args.get("mac")

    return get_sessions_calendar(start_date, end_date, mac)


@app.route("/sessions/<mac>", methods=["GET"])
@validate_request(
    operation_id="get_device_sessions",
    summary="Get Device Sessions",
    description="Retrieve sessions for a specific device.",
    path_params=[{"name": "mac", "description": "Device MAC address", "schema": {"type": "string"}}],
    query_params=[{"name": "period", "description": "Time period", "required": False, "schema": {"type": "string", "default": "1 day"}}],
    tags=["sessions"],
    auth_callable=is_authorized
)
def api_device_sessions(mac, payload=None):
    period = request.args.get("period", "1 day")
    return get_device_sessions(mac, period)


@app.route("/sessions/session-events", methods=["GET"])
@validate_request(
    operation_id="get_session_events",
    summary="Get Session Events",
    description="Retrieve events associated with sessions.",
    query_params=[
        {"name": "type",   "description": "Event type",   "required": False, "schema": {"type": "string",  "default": "all"}},
        {"name": "period", "description": "Time period",  "required": False, "schema": {"type": "string",  "default": "7 days"}},
        {"name": "page",   "description": "Page number (1-based)", "required": False, "schema": {"type": "integer", "default": 1}},
        {"name": "limit",  "description": "Rows per page (max 1000)", "required": False, "schema": {"type": "integer", "default": 100}},
        {"name": "search",  "description": "Free-text search filter",  "required": False, "schema": {"type": "string"}},
        {"name": "sortCol", "description": "Column index to sort by (0-based)", "required": False, "schema": {"type": "integer", "default": 0}},
        {"name": "sortDir", "description": "Sort direction: asc or desc",       "required": False, "schema": {"type": "string",  "default": "desc"}}
    ],
    tags=["sessions"],
    auth_callable=is_authorized
)
def api_get_session_events(payload=None):
    session_event_type = request.args.get("type", "all")
    period = get_date_from_period(request.args.get("period", "7 days"))
    page     = request.args.get("page",    1,      type=int)
    limit    = request.args.get("limit",   100,    type=int)
    search   = request.args.get("search",  None)
    sort_col = request.args.get("sortCol", 0,      type=int)
    sort_dir = request.args.get("sortDir", "desc")
    return get_session_events(session_event_type, period, page=page, limit=limit, search=search, sort_col=sort_col, sort_dir=sort_dir)


# --------------------------
# Prometheus metrics endpoint
# --------------------------
@app.route("/metrics")
@validate_request(
    operation_id="get_metrics",
    summary="Get Metrics",
    description="Get Prometheus-compatible metrics.",
    response_model=None,
    tags=["logs"],
    auth_callable=is_authorized
)
def metrics(payload=None):
    # Return Prometheus metrics as plain text (not JSON)
    return Response(get_metric_stats(), mimetype="text/plain")


# --------------------------
# In-app notifications
# --------------------------
@app.route("/messaging/in-app/write", methods=["POST"])
@validate_request(
    operation_id="write_notification",
    summary="Write Notification",
    description="Create a new in-app notification.",
    request_model=CreateNotificationRequest,
    response_model=BaseResponse,
    tags=["messaging"],
    auth_callable=is_authorized
)
def api_write_notification(payload: CreateNotificationRequest = None):
    # Use the validated payload, not the raw request body - CreateNotificationRequest's
    # truncate_content validator runs against payload.content; re-reading request.json
    # directly would silently bypass it and store the untruncated original.
    write_notification(payload.content, payload.level)
    return jsonify({"success": True})


@app.route("/messaging/in-app/unread", methods=["GET"])
@validate_request(
    operation_id="get_unread_notifications",
    summary="Get Unread Notifications",
    description="Retrieve all unread in-app notifications.",
    tags=["messaging"],
    auth_callable=is_authorized
)
def api_get_unread_notifications(payload=None):
    notifications = get_unread_notifications()
    return jsonify(notifications)


@app.route("/messaging/in-app/read/all", methods=["POST"])
@validate_request(
    operation_id="mark_all_notifications_read",
    summary="Mark All Read",
    description="Mark all in-app notifications as read.",
    response_model=BaseResponse,
    tags=["messaging"],
    auth_callable=is_authorized
)
def api_mark_all_notifications_read(payload=None):
    return jsonify(mark_all_notifications_read())


@app.route("/messaging/in-app/delete", methods=["DELETE"])
@validate_request(
    operation_id="delete_all_notifications",
    summary="Delete All Notifications",
    description="Delete all in-app notifications.",
    response_model=BaseResponse,
    tags=["messaging"],
    auth_callable=is_authorized
)
def api_delete_all_notifications(payload=None):
    return delete_notifications()


@app.route("/messaging/in-app/delete/<guid>", methods=["DELETE"])
@validate_request(
    operation_id="delete_notification",
    summary="Delete Notification",
    description="Delete a specific notification by GUID.",
    path_params=[{
        "name": "guid",
        "description": "Notification GUID",
        "schema": {"type": "string"}
    }],
    response_model=BaseResponse,
    tags=["messaging"],
    auth_callable=is_authorized
)
def api_delete_notification(guid, payload=None):
    """Delete a single notification by GUID."""
    result = delete_notification(guid)
    if result.get("success"):
        return jsonify({"success": True})
    else:
        return jsonify({"success": False, "message": "ERROR", "error": result.get("error")}), 500


@app.route("/messaging/in-app/read/<guid>", methods=["POST"])
@validate_request(
    operation_id="mark_notification_read",
    summary="Mark Notification Read",
    description="Mark a specific notification as read by GUID.",
    path_params=[{
        "name": "guid",
        "description": "Notification GUID",
        "schema": {"type": "string"}
    }],
    response_model=BaseResponse,
    tags=["messaging"],
    auth_callable=is_authorized
)
def api_mark_notification_read(guid, payload=None):
    """Mark a single notification as read by GUID."""
    result = mark_notification_as_read(guid)
    if result.get("success"):
        return jsonify({"success": True})
    else:
        return jsonify({"success": False, "message": "ERROR", "error": result.get("error")}), 500


# --------------------------
# SYNC endpoint
# --------------------------
@app.route("/sync", methods=["GET"])
@validate_request(
    operation_id="sync_data_pull",
    summary="Sync Data Pull",
    description="Pull synchronization data.",
    response_model=SyncPullResponse,
    tags=["sync"],
    auth_callable=is_authorized
)
def sync_endpoint_get(payload=None):
    return handle_sync_get()


@app.route("/sync", methods=["POST"])
@validate_request(
    operation_id="sync_data_push",
    summary="Sync Data Push",
    description="Push synchronization data.",
    request_model=SyncPushRequest,
    tags=["sync"],
    auth_callable=is_authorized
)
def sync_endpoint_post(payload=None):
    return handle_sync_post()


# --------------------------
# Auth endpoint
# --------------------------
@app.route("/api/auth/login", methods=["POST"])
@validate_request(
    operation_id="login",
    summary="Login",
    description="Authenticate via the active provider and return the provider used.",
    request_model=LoginRequest,
    response_model=LoginResponse,
    tags=["auth"]
)
def login(payload=None):
    """Authenticate a browser and issue a signed session cookie.

    Deliberately not gated by is_authorized() - an auth endpoint cannot
    require the credential it exists to establish. Its protection is the
    Origin check and the per-IP rate limiter, both of which run before the
    potentially expensive provider call.
    """
    if not _is_allowed_browser_origin():
        mylog("minimal", [f"[auth] Rejected login attempt from disallowed origin {sanitize_for_log(request.headers.get('Origin', ''))}"])
        return jsonify(
            {
                "success": False,
                "message": "Origin not allowed",
                "error": "Forbidden",
            }
        ), 403

    client_ip = _get_login_client_ip()

    if not _try_reserve_login_attempt(client_ip):
        mylog("minimal", [f"[auth] Rate-limited login attempt from {client_ip}"])
        return jsonify(
            {
                "success": False,
                "message": "Too many failed attempts. Try again later.",
                "error": "Too many failed attempts. Try again later.",
            }
        ), 429

    # Password protection disabled: issue a session with no credential checked
    # at all. This is the faithful migration of the legacy behaviour (anyone who
    # can reach the app is treated as authenticated) and is NOT an alternative
    # "secure" login - with it on, the cookie issued here is accepted on every
    # protected route in place of API_TOKEN. The identity is always the one
    # recognised admin, never a username the caller supplied.
    if not _is_password_protection_enabled():
        _clear_failed_logins(client_ip)
        mylog("minimal", ["[auth] Password protection is disabled - issuing a session without checking a credential"])
        return _session_response(
            {
                "success": True,
                "message": "Authentication successful",
                "username": admin_principal().username,
                "provider": "local",
            }
        )

    username = (payload.username or admin_principal().username).strip() if payload is not None else admin_principal().username
    password = payload.password if payload is not None else ""

    result = AuthManager().authenticate(username, password)
    if result.success:
        _clear_failed_logins(client_ip)
        return _session_response(
            {
                "success": True,
                "message": "Authentication successful",
                "username": result.username,
                "provider": result.provider,
            }
        )

    return jsonify(
        {
            "success": False,
            "message": "Invalid credentials",
            "error": "Invalid credentials",
        }
    ), 401


@app.route("/api/auth/logout", methods=["POST"])
@validate_request(
    operation_id="logout",
    summary="Logout",
    description="Clear this browser's session cookie.",
    response_model=BaseResponse,
    tags=["auth"]
)
def logout(payload=None):
    """Expire this browser's own session cookie.

    Clears one browser's copy only. The signed value itself stays verifiable
    until its embedded expiry passes or the signing secret is rotated - there
    is no server-side session record to delete, so this is a UX affordance,
    not a revocation mechanism.

    Deliberately not gated by is_authorized(): clearing a cookie that is
    already missing or expired is a harmless no-op, not something that needs
    a valid credential to perform, and an ordinary logged-out visitor
    clicking "sign out" (e.g. a UI race, or a second tab) must not alert.
    Still requires the Origin check and the CSRF header on its own - the
    same two checks is_authorized()'s cookie branch and login() already
    require. The default CORS_ORIGINS=["*"] with supports_credentials=True
    means a same-site sibling origin can still get this cookie attached
    and can set the fixed UI_CSRF_HEADER value itself, so the header alone
    doesn't block that origin - only the Origin check does (see its own
    comment at _is_allowed_browser_origin()'s other call sites). Both are
    an orthogonal concern from whether the credential being cleared is
    itself valid, so neither is dropped along with is_authorized(). Uses
    the same narrower-than-is_authorized() alerting policy
    auth_session_status() already established: MISSING/EXPIRED are this
    endpoint's routine shape and stay quiet, INVALID (a tampered cookie)
    is still a distinguishable forgery signal worth flagging.
    """
    if not _is_allowed_browser_origin():
        mylog("verbose", [f"[api] Logout request from a disallowed Origin ({sanitize_for_log(request.headers.get('Origin', ''))}). Access denied."])
        return jsonify({"success": False, "message": "Disallowed origin", "error": "Forbidden"}), 403
    if not _has_ui_csrf_header():
        return jsonify({"success": False, "message": "Missing required header", "error": "Forbidden"}), 403

    result = auth_session.get_session_from_request(request)
    if result.status is SessionStatus.INVALID:
        msg = "[api] Tampered or malformed session cookie presented to the logout endpoint."
        write_notification(msg, "alert")
        mylog("verbose", [msg])

    response = jsonify({"success": True, "message": "Signed out"})
    auth_session.clear_session(response, request)
    return response, 200


@app.route("/api/auth/session", methods=["GET"])
@validate_request(
    operation_id="auth_session",
    summary="Session Status",
    description="Report whether the request carries a valid session cookie.",
    response_model=SessionStatusResponse,
    tags=["auth"]
)
def auth_session_status(payload=None):
    """Report whether this browser currently holds a valid session.

    Exempt from is_authorized() because an unauthenticated visitor hitting it
    is its entire normal use case. Alerting is deliberately narrower than
    is_authorized()'s: a missing or expired cookie is the routine shape of
    this call, while a tampered one is still a distinguishable "someone is
    trying to forge a session" signal worth flagging. success is always
    true here - the check itself completed - distinct from authenticated,
    which is the (possibly negative) answer it found.
    """
    result = auth_session.get_session_from_request(request)

    if result.status is SessionStatus.VALID:
        return jsonify({"success": True, "authenticated": True, "username": result.principal.username}), 200

    if result.status is SessionStatus.INVALID:
        msg = "[api] Tampered or malformed session cookie presented to the session status endpoint."
        write_notification(msg, "alert")
        mylog("verbose", [msg])

    return jsonify({"success": True, "authenticated": False}), 200


@app.route("/auth", methods=["GET"])
@validate_request(
    operation_id="check_auth",
    summary="Check Authentication",
    description="Check if the current API token is valid. Note: tokens must be generated externally via the UI or CLI.",
    response_model=BaseResponse,
    tags=["auth"],
    auth_callable=is_authorized
)
def check_auth(payload=None):
    if request.method == "GET":
        return jsonify({"success": True, "message": "Authentication check successful"}), 200


# Remember Me is now implemented via cookies only (no API endpoints required)


# --------------------------
# Health endpoint
# --------------------------
@app.route("/health", methods=["GET"])
@validate_request(
    operation_id="check_health",
    summary="System Health Check",
    description="Retrieve system vitality metrics including database size, memory pressure, system load, disk usage, CPU temperature, and the NetAlertX process's own CPU%/RSS.",
    response_model=HealthCheckResponse,
    tags=["system", "health"],
    auth_callable=is_authorized
)
def check_health(payload=None):
    """Get system health metrics for monitoring and diagnostics."""
    try:
        health_data = get_health_status()
        return jsonify({"success": True, **health_data}), 200
    except Exception as e:
        mylog("none", [f"[health] Error retrieving health status: {e}"])
        return jsonify({
            "success": False,
            "error": "Failed to retrieve health status",
            "message": "Internal server error"
        }), 500


@app.route("/languages", methods=["GET"])
@validate_request(
    operation_id="get_languages",
    summary="Get Supported Languages",
    description="Returns the canonical list of supported UI languages loaded from languages.json.",
    response_model=LanguagesResponse,
    tags=["system", "languages"],
    auth_callable=is_authorized
)
def list_languages(payload=None):
    """Return the canonical language registry."""
    try:
        data = get_languages()
        return jsonify({"success": True, **data}), 200
    except FileNotFoundError:
        return jsonify({
            "success": False,
            "error": "languages.json not found",
            "message": "Language registry file is missing"
        }), 500
    except ValueError as e:
        return jsonify({
            "success": False,
            "error": str(e),
            "message": "Language registry file is malformed"
        }), 500


# --------------------------
# Plugin Stats endpoint
# --------------------------
@app.route("/plugins/stats", methods=["GET"])
@validate_request(
    operation_id="get_plugin_stats",
    summary="Get Plugin Row Counts",
    description="Return per-plugin row counts across Objects, Events, and History tables. Optionally filter by foreignKey (MAC).",
    response_model=PluginStatsResponse,
    tags=["plugins"],
    auth_callable=is_authorized,
    query_params=[{
        "name": "foreignKey",
        "in": "query",
        "required": False,
        "description": "Filter counts to rows matching this foreignKey (typically a MAC address)",
        "schema": {"type": "string"}
    }]
)
def api_plugin_stats(payload=None):
    """Get per-plugin row counts, optionally filtered by foreignKey."""
    foreign_key = request.args.get("foreignKey", None)
    handler = PluginObjectInstance()
    data = handler.getStats(foreign_key)
    return jsonify({"success": True, "data": data})


# --------------------------
# Plugin Run endpoint
# --------------------------
@app.route("/plugin/<prefix>/run", methods=["POST"])
@validate_request(
    operation_id="run_plugin",
    summary="Run Plugin",
    description="Manually trigger an on-demand run of a plugin by its unique prefix, regardless of its "
                 "configured RUN schedule (e.g. used by the 'Run Plugin' device custom property action).",
    path_params=[{
        "name": "prefix",
        "description": "Plugin unique prefix (e.g. NMAPDEV, ARPSCAN)",
        "schema": {"type": "string"}
    }],
    response_model=BaseResponse,
    tags=["plugins"],
    validation_error_code=400,
    auth_callable=is_authorized
)
def api_run_plugin(prefix, payload=None):
    loaded_plugins = get_setting_value('LOADED_PLUGINS')
    if prefix not in loaded_plugins:
        return jsonify({"success": False, "error": f"Invalid plugin. Must be one of: {', '.join(loaded_plugins)}"}), 400

    queue = UserEventsQueueInstance()
    queue.add_event(f"run|{prefix}")

    return jsonify({"success": True, "message": f"Run triggered for plugin: {prefix}"}), 200


# --------------------------
# Background Server Start
# --------------------------
# Mount SSE endpoints after is_authorized is defined (avoid circular import)
create_sse_endpoint(app, is_authorized)

# Apply environment-driven MCP disablement by regenerating the OpenAPI spec.
# This populates the registry and applies any operation IDs listed in MCP_DISABLED_TOOLS.
try:
    get_openapi_spec(force_refresh=True, flask_app=app)
    mylog("verbose", [f"[MCP] Applied MCP_DISABLED_TOOLS: {os.environ.get('MCP_DISABLED_TOOLS', '')}"])
except Exception as e:
    mylog("none", [f"[MCP] Error applying MCP_DISABLED_TOOLS: {e}"])


# Matches the API_TOKEN value in a "?token=<value>" query parameter inside a
# request line, wherever it appears - not scoped to /mcp specifically, since
# the app's own request log must never contain a real credential value
# regardless of which route it came in on.
_QUERY_TOKEN_RE = re.compile(r'(token=)[^&\s]+')


class RedactQueryTokenFilter(logging.Filter):
    """Redacts a "?token=<value>" query parameter from werkzeug's per-request
    log line before it's written, mirroring nginx's own access/error log
    scoping for MCP query-string auth (see netalertx.conf.template's `/mcp`
    location blocks) - the application's own request log must not re-leak
    the same credential nginx already stops logging. Acts on the log record's
    raw args (the request line werkzeug.serving.WSGIRequestHandler.log_request()
    passes to logger.log(level, '"%s" %s %s', self.requestline, code, size))
    rather than the already-formatted message string, so it works regardless
    of how the final message happens to be assembled.
    """

    def filter(self, record: logging.LogRecord) -> bool:
        if record.args:
            record.args = tuple(
                _QUERY_TOKEN_RE.sub(r'\1<redacted>', arg) if isinstance(arg, str) else arg
                for arg in record.args
            )
        return True


def start_server(graphql_port, app_state):
    """Start the GraphQL server in a background thread."""

    if app_state.graphQLServerStarted == 0:
        mylog("verbose", [f"[graphql endpoint] Starting on port: {graphql_port}"])

        # Every settings-dependent global gets set up here, once, after
        # importConfigs() has run and strictly before the first request can
        # arrive - see _configure_after_settings_ready()'s own docstring and
        # the banner comment above _cors_origins for why this can't happen at
        # module-import time instead.
        _configure_after_settings_ready()

        # werkzeug's own per-request logger (the one app.run() below installs
        # a WSGIRequestHandler against) logs the raw request line, query
        # string included, for every request - including ?token=<value> on
        # /mcp (or any unaccepted query-token attempt on other routes), reached
        # either through nginx or directly on this port. Must be registered
        # before app.run() starts serving, and only once (this branch already
        # only runs once per process, guarded by graphQLServerStarted above).
        logging.getLogger("werkzeug").addFilter(RedactQueryTokenFilter())

        # First check environment variable override (direct env like FLASK_DEBUG)
        env_val = get_env_setting_value("FLASK_DEBUG", None)
        if env_val is not None:
            flask_debug = bool(env_val)
            mylog("verbose", [f"[graphql endpoint] Flask debug mode: {flask_debug} (FLASK_DEBUG env override)"])
        else:
            # Fall back to configured setting `FLASK_DEBUG` (from app.conf / overrides)
            flask_debug = get_setting_value("FLASK_DEBUG")
            # Normalize value to boolean in case it's stored as a string
            if isinstance(flask_debug, str):
                flask_debug = flask_debug.strip().lower() in ("1", "true", "yes", "on")
            else:
                flask_debug = bool(flask_debug)

            mylog("verbose", [f"[graphql endpoint] Flask debug mode: {flask_debug} (FLASK_DEBUG setting)"])

        # Start Flask app in a separate thread. daemon=True so a main-thread
        # crash doesn't leave this thread running forever as the only thing
        # keeping the process alive - see server/__main__.py's main loop.
        thread = threading.Thread(
            target=lambda: app.run(
                host="0.0.0.0", port=graphql_port, threaded=True,debug=flask_debug, use_reloader=False
            ),
            daemon=True,
        )
        thread.start()

        # Pass Application "VERSION" into the app_state
        buildTimestamp, newBuildVersion = getBuildTimeStampAndVersion()

        # Update the state to indicate the server has started
        app_state = updateState("Process: Idle", None, None, None, 1)


if __name__ == "__main__":
    # This block is for running the server directly for testing purposes
    # In production, start_server is called from api.py
    pass
