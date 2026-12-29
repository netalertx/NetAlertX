"""
Endpoint-level tests for cookie sessions: ``is_authorized()``'s Bearer/cookie
precedence, the reachability of ``/api/auth/login`` without a pre-existing
credential, ``/api/auth/logout``, and ``GET /api/auth/session``.
"""

import hashlib
import os
import sys

import pytest
from unittest.mock import patch

# Register NetAlertX directories
INSTALL_PATH = os.getenv("NETALERTX_APP", "/app")
sys.path.extend([f"{INSTALL_PATH}/server/plugins", f"{INSTALL_PATH}/server"])

from helper import get_setting_value  # noqa: E402
from auth import session as session_mod  # noqa: E402
from auth.session import Principal, SessionStatus, create_session  # noqa: E402
from api_server import api_server_start as api  # noqa: E402
from api_server.api_server_start import (  # noqa: E402
    app,
    UI_CSRF_HEADER,
    _failed_logins,
    _failed_logins_lock,
)

_DEFAULT_PW = "123456"
_DEFAULT_PW_HASH = hashlib.sha256(_DEFAULT_PW.encode()).hexdigest()

#: A protected route gated by is_authorized() - the cheapest stand-in for any
#: of the data routes the browser reaches through nginx's /server/ prefix.
PROTECTED_ROUTE = "/auth"


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture(scope="module", autouse=True)
def session_secret(tmp_path_factory):
    """Load a throwaway signing secret so no test touches the real config folder."""
    secret_path = tmp_path_factory.mktemp("session") / "auth_session_secret"
    session_mod.load_session_secret(path=str(secret_path), force_reload=True)
    yield secret_path
    session_mod._session_secret = None


@pytest.fixture(autouse=True)
def reset_login_rate_limiter():
    """Ensure rate-limiter state does not leak between tests."""
    with _failed_logins_lock:
        _failed_logins.clear()
    yield
    with _failed_logins_lock:
        _failed_logins.clear()


@pytest.fixture
def alerts(monkeypatch):
    """Capture every write_notification() call is_authorized()/the endpoints make."""
    recorded = []
    monkeypatch.setattr(api, "write_notification", lambda message, level: recorded.append((level, message)))
    return recorded


@pytest.fixture(scope="session")
def api_token():
    """Load API token from system settings (same as the other endpoint tests)."""
    return get_setting_value("API_TOKEN")


@pytest.fixture
def client():
    """Flask test client."""
    with app.test_client() as client:
        yield client


@pytest.fixture
def password_enabled(monkeypatch):
    """Force the password-protected configuration for the duration of a test."""
    monkeypatch.setattr(api, "_is_password_protection_enabled", lambda: True)


@pytest.fixture
def password_disabled(monkeypatch):
    """Force the password-disabled configuration for the duration of a test."""
    monkeypatch.setattr(api, "_is_password_protection_enabled", lambda: False)


def bearer(token):
    """Return an Authorization header for *token*."""
    return {"Authorization": f"Bearer {token}"}


#: The header set a cookie-authenticated browser call carries alongside its cookie.
UI_HEADERS = {UI_CSRF_HEADER: "1"}


def send_cookie(client, value):
    """Put *value* in the test client's cookie jar as this app's session cookie.

    The jar has to be used rather than a hand-written ``Cookie`` header: the
    Werkzeug test client rebuilds that header from the jar on every request
    and drops anything set by hand.
    """
    client.set_cookie(session_mod.SESSION_COOKIE_NAME, value, domain="localhost", path="/")


def valid_cookie():
    """Return a freshly signed cookie value for the admin identity."""
    return create_session(Principal(username="admin"))


def expired_cookie():
    """Return a correctly signed cookie whose embedded expiry has already passed."""
    issued = session_mod._now_epoch() - (2 * session_mod.SESSION_LIFETIME_SECONDS)
    with patch.object(session_mod, "_now_epoch", return_value=issued):
        return create_session(Principal(username="admin"))


def tampered_cookie():
    """Return a cookie whose signature does not match its payload."""
    payload_segment, signature = valid_cookie().split(".")
    flipped = ("A" if signature[0] != "A" else "B") + signature[1:]
    return f"{payload_segment}.{flipped}"


def local_auth_patches():
    """Context managers that pin the local provider to the default password."""
    return (
        patch("auth.local_provider.get_setting_value", return_value=_DEFAULT_PW_HASH),
        patch("auth.manager.LdapProvider._read_config", return_value={"enabled": False}),
        patch("auth.manager.get_setting_value", return_value=False),
    )


def login(client, **kwargs):
    """POST /api/auth/login with the local provider pinned to the default password."""
    patches = local_auth_patches()
    for patcher in patches:
        patcher.start()
    try:
        return client.post("/api/auth/login", **kwargs)
    finally:
        for patcher in patches:
            patcher.stop()


# ---------------------------------------------------------------------------
# Reachability of the login endpoint
# ---------------------------------------------------------------------------

def test_login_is_reachable_without_any_bearer_token(client, password_enabled):
    """An auth endpoint cannot require the credential it exists to establish."""
    resp = login(client, json={"username": "admin", "password": _DEFAULT_PW})
    assert resp.status_code == 200
    assert resp.get_json()["success"] is True


def test_login_still_rate_limits_without_a_bearer_token(client, password_enabled):
    """The per-IP limiter, not a pre-existing credential, is the login's protection."""
    for _ in range(api._MAX_FAILED_ATTEMPTS):
        resp = login(client, json={"username": "admin", "password": "wrong"})
        assert resp.status_code == 401
    limited = login(client, json={"username": "admin", "password": _DEFAULT_PW})
    assert limited.status_code == 429


# ---------------------------------------------------------------------------
# Password protection resolution: SETPWD_enable_password OR LDAP_enabled
# ---------------------------------------------------------------------------

def _settings(overrides):
    """Return a get_setting_value()-shaped side_effect reading only *overrides*."""
    def _get(key, default="", use_cache=True):
        """Look up *key* in *overrides*, falling back to *default* like the real get_setting_value()."""
        return overrides.get(key, default)
    return _get


def _conf_file(overrides):
    """Return a read_config_file()-shaped stand-in, a dict of the app.conf
    values the real function would have returned - the primary mechanism
    _is_password_protection_enabled() now reads from (see its own
    docstring for why get_setting_value() alone isn't fresh enough)."""
    def _read(path):
        return dict(overrides)
    return _read


def test_password_protection_disabled_with_ldap_off_skips_credential_check(client, monkeypatch):
    """Baseline: both off - the documented password-disabled behavior, unchanged by this fix."""
    monkeypatch.setattr(api, "read_config_file", _conf_file({"SETPWD_enable_password": False, "LDAP_enabled": False}))
    resp = login(client, json={})
    assert resp.status_code == 200
    assert resp.get_json()["success"] is True


def test_ldap_enabled_forces_protection_on_even_with_setpwd_off(client, monkeypatch):
    """LDAP_enabled must force credential checking on, matching security.php:160-164's
    nax_WebProtection rule - SETPWD_enable_password alone is not the whole picture.

    Without a real LDAP server this can't exercise a successful LDAP bind, but it
    must not take the "no credential at all" shortcut either: an empty-body
    request must be rejected (401, invalid credentials), not silently issued a
    session the way the password-disabled branch does.
    """
    monkeypatch.setattr(api, "read_config_file", _conf_file({"SETPWD_enable_password": False, "LDAP_enabled": True}))
    resp = login(client, json={})
    assert resp.status_code != 200, "LDAP_enabled must not let an empty-body login through unchecked"


def test_password_protection_check_reads_app_conf_directly_not_get_setting_value(client, monkeypatch):
    """The happy path must read app.conf directly (see
    _is_password_protection_enabled()'s own docstring for why
    get_setting_value()'s cached view isn't fresh enough) - get_setting_value()
    is only a fallback for when that direct read itself fails, so it must
    not be called at all when the direct read succeeds."""
    monkeypatch.setattr(api, "read_config_file", _conf_file({"SETPWD_enable_password": False, "LDAP_enabled": False}))
    with patch.object(api, "get_setting_value") as mock_get_setting_value:
        login(client, json={})
    mock_get_setting_value.assert_not_called()


def test_password_protection_check_falls_back_to_both_settings_with_use_cache_false(client, monkeypatch):
    """If the direct app.conf read itself fails, the fallback must still
    read both settings with use_cache=False - a stale cached read of
    either would let a browser that logged in while protection was off
    keep skipping the credential check after an operator turns it on."""
    calls = []

    def recording_get_setting_value(key, default="", use_cache=True):
        """Record every (key, use_cache) call made to it, always returning False."""
        calls.append((key, use_cache))
        return False

    def _failing_read(path):
        raise OSError("boom")

    monkeypatch.setattr(api, "read_config_file", _failing_read)
    monkeypatch.setattr(api, "get_setting_value", recording_get_setting_value)
    login(client, json={})
    assert ("SETPWD_enable_password", False) in calls
    assert ("LDAP_enabled", False) in calls


# ---------------------------------------------------------------------------
# Cookie issuance and acceptance
# ---------------------------------------------------------------------------

def test_successful_login_issues_a_session_cookie(client, password_enabled):
    """A successful login returns a real credential, not just a success boolean."""
    resp = login(client, json={"username": "admin", "password": _DEFAULT_PW})
    assert resp.status_code == 200
    set_cookie = resp.headers.get("Set-Cookie", "")
    assert session_mod.SESSION_COOKIE_NAME in set_cookie
    assert "HttpOnly" in set_cookie
    assert "SameSite=Strict" in set_cookie
    assert "Path=/" in set_cookie


def test_issued_cookie_is_accepted_with_no_bearer_header(client, password_enabled, alerts):
    """The cookie is a genuine fallback when no Authorization header is offered."""
    login(client, json={"username": "admin", "password": _DEFAULT_PW})

    resp = client.get(PROTECTED_ROUTE, headers=UI_HEADERS)
    assert resp.status_code == 200
    assert alerts == []


def test_valid_cookie_without_bearer_never_alerts(client, alerts):
    """An ordinary logged-in browser must never reach the alert path."""
    send_cookie(client, valid_cookie())
    resp = client.get(PROTECTED_ROUTE, headers=UI_HEADERS)
    assert resp.status_code == 200
    assert alerts == []


def test_tampered_cookie_is_rejected_and_alerts(client, alerts):
    """A forged cookie is the cookie-equivalent of a wrong Bearer token."""
    send_cookie(client, tampered_cookie())
    resp = client.get(PROTECTED_ROUTE, headers=UI_HEADERS)
    assert resp.status_code == 403
    assert [level for level, _ in alerts] == ["alert"]


def test_expired_cookie_is_rejected_without_alerting(client, alerts):
    """A session ageing out is routine, not suspicious - it must stay quiet."""
    send_cookie(client, expired_cookie())
    resp = client.get(PROTECTED_ROUTE, headers=UI_HEADERS)
    assert resp.status_code == 403
    assert alerts == []


def test_no_credential_at_all_still_alerts(client, alerts):
    """An anonymous request to a protected route alerts exactly as it does today."""
    resp = client.get(PROTECTED_ROUTE)
    assert resp.status_code == 403
    assert [level for level, _ in alerts] == ["alert"]


# ---------------------------------------------------------------------------
# Bearer / cookie precedence
# ---------------------------------------------------------------------------

def test_valid_bearer_wins_regardless_of_cookie_state(client, api_token, alerts):
    """A machine caller keeps working no matter what the cookie contains."""
    for cookie in (None, tampered_cookie(), expired_cookie(), valid_cookie()):
        if cookie is not None:
            send_cookie(client, cookie)
        resp = client.get(PROTECTED_ROUTE, headers=bearer(api_token))
        assert resp.status_code == 200, cookie
    assert alerts == []


def test_invalid_bearer_fails_even_when_a_valid_cookie_is_present(client, alerts):
    """An explicitly supplied wrong credential is never silently overridden."""
    send_cookie(client, valid_cookie())
    resp = client.get(PROTECTED_ROUTE, headers={**bearer("INVALID-TOKEN"), **UI_HEADERS})
    assert resp.status_code == 403
    assert [level for level, _ in alerts] == ["alert"]


def test_invalid_bearer_keeps_alerting_with_no_cookie(client, alerts):
    """The pre-existing Bearer-failure alert behaviour is untouched."""
    resp = client.get(PROTECTED_ROUTE, headers=bearer("INVALID-TOKEN"))
    assert resp.status_code == 403
    assert [level for level, _ in alerts] == ["alert"]


# ---------------------------------------------------------------------------
# CSRF header
# ---------------------------------------------------------------------------

def test_cookie_authenticated_request_without_the_custom_header_is_rejected(client, alerts):
    """The uniform rule covers reads too, not only state-changing methods."""
    send_cookie(client, valid_cookie())
    resp = client.get(PROTECTED_ROUTE)
    assert resp.status_code == 403
    assert alerts == []


def test_bearer_requests_do_not_need_the_custom_header(client, api_token):
    """The header check applies to the cookie branch only."""
    resp = client.get(PROTECTED_ROUTE, headers=bearer(api_token))
    assert resp.status_code == 200


# ---------------------------------------------------------------------------
# Origin check on the cookie branch (not just /api/auth/login)
# ---------------------------------------------------------------------------

def test_cookie_authenticated_request_from_a_foreign_origin_is_rejected(client, alerts):
    """A same-site sibling on a different port still gets the browser's
    SameSite=Strict cookie attached (cookies aren't port-isolated) and can
    set the fixed, no-secret-required X-NetAlertX-UI header itself - with the
    default CORS_ORIGINS=["*"] + supports_credentials=True, Flask-CORS would
    otherwise let that origin both send this request and read its response.
    The cookie branch must reject it the same way /api/auth/login already
    does, not rely on CORS (a response-readability control) as if it were an
    authorization control. No Host override here - send_cookie() scopes the
    cookie to domain="localhost", and the test client's own default Host
    already matches that, so only Origin needs to vary to exercise the
    foreign-vs-matching cases without losing the cookie to a domain mismatch.
    """
    send_cookie(client, valid_cookie())
    resp = client.get(PROTECTED_ROUTE, headers={
        **UI_HEADERS,
        "Origin": "http://evil.example.com:8080",
    })
    assert resp.status_code == 403


def test_cookie_authenticated_request_with_no_origin_header_still_works(client, alerts):
    """Non-browser callers (and the legacy PHP relay) send no Origin at all -
    unaffected, matching the login endpoint's own same exemption."""
    send_cookie(client, valid_cookie())
    resp = client.get(PROTECTED_ROUTE, headers=UI_HEADERS)
    assert resp.status_code == 200


def test_cookie_authenticated_request_matching_its_own_host_is_accepted(client, alerts):
    """A same-origin browser request (the real newui/ page) is unaffected."""
    send_cookie(client, valid_cookie())
    resp = client.get(PROTECTED_ROUTE, headers={
        **UI_HEADERS,
        "Origin": "http://localhost",
    })
    assert resp.status_code == 200


def test_cookie_authenticated_request_never_treats_a_wildcard_cors_entry_as_an_allowed_origin(client, monkeypatch):
    """A wildcard CORS entry and an open cookie-origin check are not the same
    risk tolerance - mirrors the login endpoint's own existing guarantee."""
    monkeypatch.setattr(api, "_cors_origins", ["*"])
    send_cookie(client, valid_cookie())
    resp = client.get(PROTECTED_ROUTE, headers={
        **UI_HEADERS,
        "Origin": "https://evil.example.com",
    })
    assert resp.status_code == 403


# ---------------------------------------------------------------------------
# Logout
# ---------------------------------------------------------------------------

def test_logout_clears_the_cookie_with_identical_attributes(client):
    """A Path/Secure/SameSite mismatch silently fails to clear it in some browsers."""
    send_cookie(client, valid_cookie())
    resp = client.post("/api/auth/logout", headers=UI_HEADERS)
    assert resp.status_code == 200
    cleared = resp.headers["Set-Cookie"]
    assert cleared.startswith(f"{session_mod.SESSION_COOKIE_NAME}=;")
    assert "Path=/" in cleared
    assert "HttpOnly" in cleared
    assert "SameSite=Strict" in cleared


def test_request_after_logout_without_the_cookie_is_rejected(client, alerts):
    """A browser that no longer holds the cookie is treated as any other anonymous caller."""
    send_cookie(client, valid_cookie())
    client.post("/api/auth/logout", headers=UI_HEADERS)
    resp = client.get(PROTECTED_ROUTE, headers=UI_HEADERS)
    assert resp.status_code == 403


def test_replaying_the_original_cookie_after_logout_still_succeeds(client):
    """Logout is UX, not revocation: a stateless cookie stays verifiable until it expires.

    Asserted directly so neither the implementation nor a future reader can
    quietly assume logout revokes the credential server-side - the only real
    revocation lever in this design is rotating the signing secret.
    """
    cookie = valid_cookie()
    send_cookie(client, cookie)
    client.post("/api/auth/logout", headers=UI_HEADERS)

    # Re-sent by hand, deliberately not relying on the browser's own jar - the
    # point is that the credential itself is still accepted.
    send_cookie(client, cookie)
    replayed = client.get(PROTECTED_ROUTE, headers=UI_HEADERS)
    assert replayed.status_code == 200


def test_logout_requires_the_custom_header(client):
    """Forging a cross-site logout is a nuisance; the uniform rule blocks it for free."""
    send_cookie(client, valid_cookie())
    resp = client.post("/api/auth/logout")
    assert resp.status_code == 403


def test_logout_with_an_expired_cookie_still_succeeds(client):
    """An expired cookie is this endpoint's routine shape, not a reason to reject the request.

    logout() is not gated by is_authorized() - that gate's own EXPIRED
    branch returns False (401/403), which would make "sign out" itself fail
    for the exact visitor it exists to help: one whose session already aged
    out and who just wants their stale cookie cleared.
    """
    send_cookie(client, expired_cookie())
    resp = client.post("/api/auth/logout", headers=UI_HEADERS)
    assert resp.status_code == 200
    assert resp.headers["Set-Cookie"].startswith(f"{session_mod.SESSION_COOKIE_NAME}=;")


def test_logout_with_no_cookie_at_all_succeeds_without_alerting(client, alerts):
    """A no-cookie logout is an ordinary UI race (already signed out, a second tab), not a forgery attempt."""
    resp = client.post("/api/auth/logout", headers=UI_HEADERS)
    assert resp.status_code == 200
    assert alerts == []


def test_logout_with_a_tampered_cookie_still_clears_it_and_alerts(client, alerts):
    """A forged cookie reaching logout is still a distinguishable forgery signal, same as everywhere else."""
    send_cookie(client, tampered_cookie())
    resp = client.post("/api/auth/logout", headers=UI_HEADERS)
    assert resp.status_code == 200
    assert resp.headers["Set-Cookie"].startswith(f"{session_mod.SESSION_COOKIE_NAME}=;")
    assert len(alerts) == 1
    assert alerts[0][0] == "alert"


# ---------------------------------------------------------------------------
# Session-probe endpoint
# ---------------------------------------------------------------------------

def test_session_endpoint_reports_unauthenticated_without_alerting(client, alerts):
    """A logged-out visitor hitting this endpoint is its designed-for case."""
    resp = client.get("/api/auth/session")
    assert resp.status_code == 200
    # success: the check itself ran fine - distinct from authenticated,
    # which is the (negative, routine) answer it found. The api-development
    # skill's MANDATORY rule applies to every response regardless of what
    # the answer turns out to be.
    assert resp.get_json() == {"success": True, "authenticated": False}
    assert alerts == []


def test_session_endpoint_reports_the_signed_in_username(client, alerts):
    """A valid cookie resolves to the identity it was signed for."""
    send_cookie(client, valid_cookie())
    resp = client.get("/api/auth/session")
    assert resp.status_code == 200
    assert resp.get_json() == {"success": True, "authenticated": True, "username": "admin"}
    assert alerts == []


def test_session_endpoint_stays_quiet_for_an_expired_cookie(client, alerts):
    """A session ageing out is the routine shape of hitting this endpoint."""
    send_cookie(client, expired_cookie())
    resp = client.get("/api/auth/session")
    assert resp.get_json() == {"success": True, "authenticated": False}
    assert alerts == []


def test_session_endpoint_alerts_on_a_tampered_cookie(client, alerts):
    """A forged cookie is worth flagging even on an endpoint needing no credential."""
    send_cookie(client, tampered_cookie())
    resp = client.get("/api/auth/session")
    assert resp.get_json() == {"success": True, "authenticated": False}
    assert [level for level, _ in alerts] == ["alert"]


# ---------------------------------------------------------------------------
# Password-disabled configuration
# ---------------------------------------------------------------------------

def test_password_disabled_login_succeeds_with_no_password_submitted(client, password_disabled):
    """Disabling password protection auto-issues a session, matching legacy's own stance."""
    resp = client.post("/api/auth/login", json={})
    assert resp.status_code == 200
    body = resp.get_json()
    assert body["success"] is True
    assert body["username"] == "admin"
    raw = resp.headers["Set-Cookie"].split(";")[0].split("=", 1)[1]
    assert session_mod.validate_session(raw).principal == Principal(username="admin", roles=("admin",))


def test_password_disabled_login_ignores_any_submitted_username(client, password_disabled):
    """The identity written into the cookie is never chosen by the caller."""
    resp = client.post("/api/auth/login", json={"username": "root", "password": "anything"})
    assert resp.status_code == 200
    raw = resp.headers["Set-Cookie"].split(";")[0].split("=", 1)[1]
    assert session_mod.validate_session(raw).principal.username == "admin"


def test_password_state_is_read_server_side_only(client, password_enabled):
    """A request-body field claiming the password is disabled gets no special treatment."""
    resp = login(client, json={
        "username": "admin",
        "password": "wrong",
        "password_disabled": True,
        "skip_password": True,
        "SETPWD_enable_password": False,
    })
    assert resp.status_code == 401


# ---------------------------------------------------------------------------
# Password-protection staleness (the "stale disabled-protection response" finding)
# ---------------------------------------------------------------------------

def test_is_password_protection_enabled_reads_app_conf_directly_not_a_stale_setting_cache():
    """_is_password_protection_enabled() must answer from a direct,
    uncached app.conf read - get_setting_value()'s own underlying
    conf.mySettings snapshot is refreshed only by the main loop's periodic
    importConfigs() cycle, not on every request, and use_cache=False alone
    doesn't bypass that snapshot (it only skips a second, unrelated cache
    layer in front of it). Confirmed live that this cycle can lag a
    just-saved app.conf change by minutes under load, not the ~20s assumed
    when use_cache=False was added. Mocking get_setting_value() to the
    *opposite* answer than the direct file read proves the function
    actually uses the fresh read for its real decision, not the cached
    path - this file (unlike test_auth_endpoints.py) has no autouse
    override of _is_password_protection_enabled, so this exercises the
    real function, not a test-fixture stand-in."""
    with patch.object(api, "read_config_file", return_value={"SETPWD_enable_password": True, "LDAP_enabled": False}), \
         patch.object(api, "get_setting_value", return_value=False):
        assert api._is_password_protection_enabled() is True


def test_is_password_protection_enabled_falls_back_to_cached_value_on_file_read_failure():
    """A transient failure reading app.conf directly (e.g. saveSettings()
    briefly truncating it mid-rewrite) must fall back to the pre-existing
    get_setting_value() reads, not raise - the same behavior this
    function already had before the direct-read fix, not a new risk."""
    with patch.object(api, "read_config_file", side_effect=OSError("boom")), \
         patch.object(api, "get_setting_value", return_value=True):
        assert api._is_password_protection_enabled() is True


def test_login_does_not_skip_credential_check_when_app_conf_enables_protection_but_cached_setting_is_stale(client):
    """The actual exploit scenario: enabling password protection writes
    app.conf immediately, but the backend's own cached settings snapshot
    can still say "disabled" for a real, measured window. Before reading
    app.conf directly, login() would see that stale "disabled" value, skip
    AuthManager entirely, and return success:true for *any* submitted
    password - letting front/index.php create a fully authenticated PHP
    session with no credential ever checked, for as long as that window
    lasted. This simulates exactly that staleness (app.conf says enabled,
    the cached setting path says disabled, deliberately not using the
    password_enabled/password_disabled fixtures since those monkeypatch
    _is_password_protection_enabled() itself, bypassing the exact code
    path this test exists to exercise) and asserts the wrong password is
    still rejected rather than silently accepted.
    """
    with patch.object(api, "read_config_file", return_value={"SETPWD_enable_password": True, "LDAP_enabled": False}), \
         patch.object(api, "get_setting_value", return_value=False):
        resp = login(client, json={"username": "admin", "password": "totally_wrong"})
    assert resp.status_code == 401
    body = resp.get_json()
    assert body is not None
    assert body.get("success") is False


def test_password_disabled_cookie_reaches_protected_routes_with_no_api_token(client, password_disabled):
    """With password protection off, API_TOKEN is bypassable through this path, by design.

    This is the trust-boundary consequence of the password-disabled decision,
    not an undetected regression: the cookie this flow issues is accepted as a
    full substitute for the Bearer token on every protected route.
    """
    client.post("/api/auth/login", json={})

    resp = client.get(PROTECTED_ROUTE, headers=UI_HEADERS)
    assert resp.status_code == 200


def test_password_enabled_still_requires_a_correct_password(client, password_enabled):
    """The password-enabled path is unaffected by the disabled-case branch."""
    assert login(client, json={"username": "admin", "password": "wrong"}).status_code == 401
    assert login(client, json={"username": "admin", "password": _DEFAULT_PW}).status_code == 200


# ---------------------------------------------------------------------------
# Login Origin check
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("host", ["192.168.1.50:20211", "netalertx.example.com", "localhost"])
def test_login_accepts_an_origin_matching_the_requests_own_host(client, password_enabled, host):
    """Comparing the request to itself works for a LAN IP and a real hostname too."""
    resp = login(client, json={"username": "admin", "password": _DEFAULT_PW}, headers={
        "Host": host,
        "Origin": f"http://{host}",
    })
    assert resp.status_code == 200


def test_login_accepts_a_request_with_no_origin_header(client, password_enabled):
    """Non-browser callers (and the legacy PHP relay) send no Origin at all."""
    resp = login(client, json={"username": "admin", "password": _DEFAULT_PW})
    assert resp.status_code == 200


def test_login_rejects_a_foreign_origin_before_the_rate_limiter(client, password_enabled, monkeypatch):
    """The expensive path never runs for a request that was always going to be rejected."""
    reserved = []
    monkeypatch.setattr(api, "_try_reserve_login_attempt", lambda ip: reserved.append(ip) or True)

    resp = login(client, json={"username": "admin", "password": _DEFAULT_PW}, headers={
        "Host": "netalertx.example.com",
        "Origin": "https://evil.example.com",
    })
    assert resp.status_code == 403
    assert reserved == []


def test_login_accepts_a_deliberately_configured_foreign_origin(client, password_enabled, monkeypatch):
    """A separate dev frontend is the case the configured allowlist exists for."""
    monkeypatch.setattr(api, "_cors_origins", ["http://localhost:5173"])
    resp = login(client, json={"username": "admin", "password": _DEFAULT_PW}, headers={
        "Host": "localhost:20211",
        "Origin": "http://localhost:5173",
    })
    assert resp.status_code == 200


def test_login_never_reads_a_wildcard_allowlist_as_accept_anything(client, password_enabled, monkeypatch):
    """A wildcard CORS entry and an open login-origin check are not the same risk."""
    monkeypatch.setattr(api, "_cors_origins", ["*"])
    resp = login(client, json={"username": "admin", "password": _DEFAULT_PW}, headers={
        "Host": "netalertx.example.com",
        "Origin": "https://evil.example.com",
    })
    assert resp.status_code == 403


def test_login_origin_scheme_follows_the_trusted_proxy_rule(client, password_enabled):
    """Behind the local nginx, the external scheme comes from X-Forwarded-Proto."""
    resp = login(client, json={"username": "admin", "password": _DEFAULT_PW}, headers={
        "Host": "netalertx.example.com",
        "Origin": "https://netalertx.example.com",
        "X-Forwarded-Proto": "https",
    }, environ_base={"REMOTE_ADDR": "127.0.0.1"})
    assert resp.status_code == 200


def test_login_cookie_is_secure_behind_a_trusted_https_proxy(client, password_enabled):
    """A correctly configured HTTPS deployment must not get a non-Secure cookie."""
    resp = login(client, json={"username": "admin", "password": _DEFAULT_PW}, headers={
        "Host": "netalertx.example.com",
        "Origin": "https://netalertx.example.com",
        "X-Forwarded-Proto": "https",
    }, environ_base={"REMOTE_ADDR": "127.0.0.1"})
    assert "Secure" in resp.headers["Set-Cookie"]


def test_login_cookie_is_not_secure_when_the_header_comes_from_an_untrusted_peer(client, password_enabled):
    """X-Forwarded-Proto is believed only from the actual local proxy."""
    resp = login(client, json={"username": "admin", "password": _DEFAULT_PW}, headers={
        "Host": "netalertx.example.com",
        "Origin": "http://netalertx.example.com",
        "X-Forwarded-Proto": "https",
    }, environ_base={"REMOTE_ADDR": "203.0.113.50"})
    assert resp.status_code == 200
    assert "Secure" not in resp.headers["Set-Cookie"]


# ---------------------------------------------------------------------------
# Preflight exemption
# ---------------------------------------------------------------------------

def test_options_preflight_needs_no_credential_of_any_kind(client, alerts):
    """The pre-existing OPTIONS exemption still holds once the cookie branch exists."""
    resp = client.options(PROTECTED_ROUTE)
    assert resp.status_code == 200
    assert alerts == []

    follow_up = client.get(PROTECTED_ROUTE)
    assert follow_up.status_code == 403


def test_session_result_contract_is_used_not_reconstructed():
    """is_authorized()'s alert/quiet split comes from the status, not a guess."""
    assert session_mod.get_session_from_request.__module__ == "auth.session"
    assert set(SessionStatus) == {
        SessionStatus.VALID,
        SessionStatus.MISSING,
        SessionStatus.EXPIRED,
        SessionStatus.INVALID,
    }


# ---------------------------------------------------------------------------
# Startup resilience: a bad session secret must not crash the whole backend
# ---------------------------------------------------------------------------

def test_configure_after_settings_ready_survives_a_broken_session_secret(monkeypatch):
    """A malformed/unreadable AUTH_SESSION_SECRET must disable cookie login only,
    not take down the API server and main loop with it.

    load_session_secret() can raise SessionSecretError (a malformed secret
    file, an unreadable one, or - the CIFS/SMB case the module itself names -
    a filesystem without hard-link support). start_server() calls
    _configure_after_settings_ready() with no try, so that exception used to
    propagate into server/__main__.py's main loop, which only absorbs
    SQLite lock errors and crashes on anything else - crash-looping the
    whole backend (scans, notifications, the legacy UI's API too) instead of
    just leaving cookie login unavailable.
    """
    monkeypatch.setattr(
        session_mod, "load_session_secret",
        lambda *a, **k: (_ for _ in ()).throw(session_mod.SessionSecretError("simulated: malformed secret")),
    )
    configure_cors_calls = []
    monkeypatch.setattr(api, "configure_cors", lambda: configure_cors_calls.append(True))

    api._configure_after_settings_ready()  # must not raise

    assert configure_cors_calls == [True], "the rest of startup must still run after the secret fails to load"
