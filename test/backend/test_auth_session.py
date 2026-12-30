"""
Unit tests for the stateless signed-session module (``server/auth/session.py``).

Deliberately Flask-free: ``session.py`` only ever duck-types the request and
response objects it is handed, so these tests pass small recorder stand-ins
instead of building a real request context.
"""

from __future__ import annotations

import base64
import errno
import hashlib
import hmac
import json
import os
import stat
import sys
import threading
from unittest.mock import patch

import pytest

# Register NetAlertX server directory so bare module imports resolve
INSTALL_PATH = os.getenv("NETALERTX_APP", "/app")
sys.path.extend([f"{INSTALL_PATH}/server", f"{INSTALL_PATH}/server/plugins"])

from auth import session as session_mod  # noqa: E402
from auth.session import (  # noqa: E402
    Principal,
    SessionResult,
    SessionSecretError,
    SessionStatus,
    clear_session,
    create_session,
    get_session_from_request,
    is_secure_request,
    load_session_secret,
    set_session_cookie,
    validate_session,
)

VALID_HEX_A = "a" * 64
VALID_HEX_B = "b" * 64


# ---------------------------------------------------------------------------
# Helpers / fixtures
# ---------------------------------------------------------------------------

class FakeRequest:
    """Minimal stand-in exposing only the attributes session.py reads."""

    def __init__(self, cookies=None, headers=None, remote_addr="127.0.0.1", is_secure=False):
        """Store the given cookies/headers/remote_addr/is_secure, defaulting to an empty, insecure, loopback request."""
        self.cookies = cookies or {}
        self.headers = headers or {}
        self.remote_addr = remote_addr
        self.is_secure = is_secure


class FakeResponse:
    """Records set_cookie()/delete_cookie() calls so attributes can be asserted."""

    def __init__(self):
        """Start with an empty call log."""
        self.calls = []

    def set_cookie(self, key, value="", **kwargs):
        """Record a set_cookie() call verbatim."""
        self.calls.append({"key": key, "value": value, **kwargs})


@pytest.fixture(autouse=True)
def isolated_secret(tmp_path, monkeypatch):
    """Point every test at its own secret file and clear the env override."""
    monkeypatch.delenv("AUTH_SESSION_SECRET", raising=False)
    secret_path = tmp_path / "auth_session_secret"
    load_session_secret(path=str(secret_path), force_reload=True)
    yield secret_path
    session_mod._session_secret = None


@pytest.fixture(autouse=True)
def stable_policy_fingerprint(monkeypatch):
    """Pin get_setting_values_fresh() to a fixed, known answer by default,
    regardless of fallback_to_cache.

    create_session() calls it with the default fallback_to_cache=True;
    validate_session() calls it with fallback_to_cache=False (see
    _policy_fingerprint()/_policy_fingerprint_or_none()'s own docstrings
    for why validation needs the no-fallback form). Both bind a session
    to the protection policy in effect when it was issued - without
    pinning this, every test calling create_session()/validate_session()
    without caring about that would instead hit this devcontainer's own
    real app.conf/app_conf_override.json, an unrelated and unstable
    dependency for tests that aren't about policy binding at all. Tests
    that *are* about it override this per-test.
    """
    monkeypatch.setattr(
        session_mod, "get_setting_values_fresh",
        lambda keys, defaults=None, use_cache=True, fallback_to_cache=True: {"SETPWD_enable_password": False, "LDAP_enabled": False},
    )


def _signed_cookie(payload: dict, secret: bytes) -> str:
    """Hand-build a cookie value for *payload*, bypassing create_session()."""
    payload_bytes = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode()
    sig = hmac.new(secret, payload_bytes, hashlib.sha256).digest()
    return f"{_b64(payload_bytes)}.{_b64(sig)}"


def _b64(raw: bytes) -> str:
    """base64url-encode *raw* without padding."""
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def _now() -> int:
    """Current epoch second, as the module itself computes it."""
    return session_mod._now_epoch()


def _temp_leftovers(directory) -> list:
    """Return any publish-time temporary files still sitting in *directory*."""
    prefix = f".{session_mod.SECRET_FILE_NAME}.tmp-"
    return sorted(p.name for p in directory.iterdir() if p.name.startswith(prefix))


# ---------------------------------------------------------------------------
# Contract shape
# ---------------------------------------------------------------------------

def test_session_status_has_exactly_four_values():
    """The enum is the four-value contract callers branch on, no more, no fewer."""
    assert {s.value for s in SessionStatus} == {"valid", "missing", "expired", "invalid"}


def test_principal_defaults_to_the_single_admin_identity():
    """Principal carries a structured identity with the one role value in use today."""
    principal = Principal(username="admin")
    assert principal.roles == ("admin",)
    with pytest.raises(Exception):
        principal.username = "someone-else"  # frozen dataclass


def test_session_result_defaults_principal_to_none():
    """A non-VALID result carries no principal."""
    assert SessionResult(status=SessionStatus.MISSING).principal is None


# ---------------------------------------------------------------------------
# Cookie round trip
# ---------------------------------------------------------------------------

def test_valid_cookie_round_trips_username_and_roles():
    """create_session/validate_session preserve the signed identity exactly."""
    cookie = create_session(Principal(username="admin", roles=("admin", "auditor")))
    result = validate_session(cookie)
    assert result.status is SessionStatus.VALID
    assert result.principal == Principal(username="admin", roles=("admin", "auditor"))


def test_roles_are_part_of_the_signed_payload():
    """roles travel in the signed bytes, not reconstructed on the read side."""
    cookie = create_session(Principal(username="admin", roles=("auditor",)))
    payload_segment = cookie.split(".")[0]
    padded = payload_segment + "=" * (-len(payload_segment) % 4)
    payload = json.loads(base64.urlsafe_b64decode(padded))
    assert payload["roles"] == ["auditor"]


def test_tampered_signature_is_invalid():
    """A flipped signature byte fails verification."""
    cookie = create_session(Principal(username="admin"))
    payload_segment, sig_segment = cookie.split(".")
    flipped = ("A" if sig_segment[0] != "A" else "B") + sig_segment[1:]
    assert validate_session(f"{payload_segment}.{flipped}").status is SessionStatus.INVALID


def test_tampered_payload_is_invalid():
    """Rewriting the payload without a matching signature fails verification."""
    cookie = create_session(Principal(username="admin"))
    sig_segment = cookie.split(".")[1]
    forged = _b64(json.dumps(
        {"username": "root", "roles": ["admin"], "iat": _now(), "exp": _now() + 60},
        separators=(",", ":"), sort_keys=True,
    ).encode())
    assert validate_session(f"{forged}.{sig_segment}").status is SessionStatus.INVALID


def test_expired_but_correctly_signed_cookie_is_expired_not_invalid():
    """Routine expiry is its own, quiet status - never the alerting INVALID bucket."""
    issued = _now() - 7200
    cookie = _signed_cookie(
        {"username": "admin", "roles": ["admin"], "iat": issued, "exp": issued + 3600},
        session_mod._require_secret(),
    )
    assert validate_session(cookie).status is SessionStatus.EXPIRED


def test_cookie_signed_with_a_rotated_secret_is_invalid(isolated_secret, tmp_path):
    """Rotating the signing secret invalidates every outstanding session."""
    cookie = create_session(Principal(username="admin"))
    rotated = tmp_path / "rotated_secret"
    rotated.write_text(VALID_HEX_B)
    load_session_secret(path=str(rotated), force_reload=True)
    assert validate_session(cookie).status is SessionStatus.INVALID


@pytest.mark.parametrize("bad_value", [
    "",
    "not-a-cookie",
    "only-one-segment",
    "a.b.c",
    "!!!.!!!",
    "..",
])
def test_structurally_broken_cookie_values_are_invalid(bad_value):
    """Anything that isn't two decodable base64url segments is rejected outright."""
    assert validate_session(bad_value).status is SessionStatus.INVALID


def test_structurally_broken_cookie_never_reaches_json_parsing(monkeypatch):
    """Verify-then-parse: json.loads must not run on an unverified payload."""
    calls = []

    def spy(*args, **kwargs):
        """Record the call and fail the test - this must never actually run."""
        calls.append(args)
        raise AssertionError("json.loads reached before signature verification")

    monkeypatch.setattr(session_mod.json, "loads", spy)
    for bad_value in ("garbage", "a.b.c", _b64(b"{}") + ".!!!!"):
        assert validate_session(bad_value).status is SessionStatus.INVALID
    assert calls == []


def test_bad_signature_never_reaches_json_parsing(monkeypatch):
    """A wrong MAC is rejected before the payload is ever parsed."""
    cookie = create_session(Principal(username="admin"))
    payload_segment = cookie.split(".")[0]
    forged = f"{payload_segment}.{_b64(b'0' * 32)}"

    def spy(*args, **kwargs):
        """Fail the test - this must never actually run."""
        raise AssertionError("json.loads reached before signature verification")

    monkeypatch.setattr(session_mod.json, "loads", spy)
    assert validate_session(forged).status is SessionStatus.INVALID


# ---------------------------------------------------------------------------
# Payload schema validation (correctly-signed, but malformed)
# ---------------------------------------------------------------------------

def _schema_cases():
    """Return (case_id, payload) pairs that must all validate to INVALID."""
    now = _now()
    return [
        ("extra_key", {"username": "admin", "roles": ["admin"], "iat": now, "exp": now + 60, "extra": 1}),
        ("missing_key", {"username": "admin", "roles": ["admin"], "exp": now + 60}),
        ("exp_equals_iat", {"username": "admin", "roles": ["admin"], "iat": now, "exp": now}),
        ("exp_before_iat", {"username": "admin", "roles": ["admin"], "iat": now, "exp": now - 10}),
        ("absurd_lifetime", {"username": "admin", "roles": ["admin"], "iat": now, "exp": now + 400 * 86400}),
        ("empty_username", {"username": "", "roles": ["admin"], "iat": now, "exp": now + 60}),
        ("non_string_username", {"username": 7, "roles": ["admin"], "iat": now, "exp": now + 60}),
        ("empty_roles", {"username": "admin", "roles": [], "iat": now, "exp": now + 60}),
        ("non_string_role", {"username": "admin", "roles": [1], "iat": now, "exp": now + 60}),
        ("empty_role_entry", {"username": "admin", "roles": [""], "iat": now, "exp": now + 60}),
        ("roles_not_a_list", {"username": "admin", "roles": "admin", "iat": now, "exp": now + 60}),
        ("non_integer_iat", {"username": "admin", "roles": ["admin"], "iat": "now", "exp": now + 60}),
        ("boolean_iat", {"username": "admin", "roles": ["admin"], "iat": True, "exp": now + 60}),
        ("future_iat", {"username": "admin", "roles": ["admin"], "iat": now + 600, "exp": now + 3600}),
        ("non_string_policy", {"username": "admin", "roles": ["admin"], "iat": now, "exp": now + 60, "policy": 10}),
        ("unexpected_extra_alongside_policy", {
            "username": "admin", "roles": ["admin"], "iat": now, "exp": now + 60, "policy": "00", "extra": 1,
        }),
    ]


@pytest.mark.parametrize("case_id,payload", _schema_cases(), ids=[c[0] for c in _schema_cases()])
def test_correctly_signed_but_malformed_payload_is_invalid(case_id, payload):
    """A payload this server could only produce through its own bug is INVALID, not EXPIRED."""
    cookie = _signed_cookie(payload, session_mod._require_secret())
    assert validate_session(cookie).status is SessionStatus.INVALID


def test_payload_that_is_not_a_json_object_is_invalid():
    """A signed JSON array/scalar is still structurally wrong."""
    for payload in ([1, 2, 3], "admin", 42):
        payload_bytes = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode()
        sig = hmac.new(session_mod._require_secret(), payload_bytes, hashlib.sha256).digest()
        assert validate_session(f"{_b64(payload_bytes)}.{_b64(sig)}").status is SessionStatus.INVALID


def test_iat_within_the_clock_skew_allowance_is_accepted():
    """A small forward clock drift must not invalidate an otherwise-good session."""
    issued = _now() + 30
    cookie = _signed_cookie(
        {"username": "admin", "roles": ["admin"], "iat": issued, "exp": issued + 3600},
        session_mod._require_secret(),
    )
    assert validate_session(cookie).status is SessionStatus.VALID


# ---------------------------------------------------------------------------
# Policy-change invalidation: a session must be bound to the
# SETPWD_enable_password/LDAP_enabled policy in effect when it was issued,
# not just signed and unexpired - otherwise enabling protection has no
# effect on a session issued while it was off, for that session's entire
# remaining lifetime.
# ---------------------------------------------------------------------------

def _set_policy(monkeypatch, setpwd_enabled, ldap_enabled):
    """Pin get_setting_values_fresh() to a specific policy for this test only."""
    monkeypatch.setattr(
        session_mod, "get_setting_values_fresh",
        lambda keys, defaults=None, use_cache=True, fallback_to_cache=True: {
            "SETPWD_enable_password": setpwd_enabled, "LDAP_enabled": ldap_enabled,
        },
    )


def test_validate_sessions_policy_check_never_uses_the_secondary_cache(monkeypatch):
    """_policy_fingerprint_or_none() (validation) must pass use_cache=False,
    the same as _policy_fingerprint() (issuance) already does.

    Without it, a key genuinely absent from app.conf still falls through
    to get_setting_value(key, default, use_cache=use_cache) inside
    _fresh_value_from_snapshot() - and use_cache=True there means a stale
    SETTINGS_SECONDARYCACHE entry wins over the correct, current
    registered default. Concretely: LDAP_enabled was True and got cached;
    an operator removes the line from app.conf entirely (not just toggles
    it) so its current authoritative default is False; a validation that
    reads the stale cached True instead of the real False could accept a
    session that should now be rejected, or vice versa. This only tests
    that the *call* passes the right flag - test/server/
    test_helper_get_setting_value_fresh.py already confirms use_cache=False
    itself correctly bypasses a stale cache for an absent key."""
    calls = []

    def recording(keys, defaults=None, use_cache=True, fallback_to_cache=True):
        calls.append(use_cache)
        return {k: False for k in keys}

    monkeypatch.setattr(session_mod, "get_setting_values_fresh", recording)
    session_mod._policy_fingerprint_or_none()
    assert calls == [False]


def test_create_session_embeds_the_current_policy_fingerprint(monkeypatch):
    """The signed payload must actually carry a policy claim - otherwise
    validate_session() has nothing to compare against later."""
    _set_policy(monkeypatch, setpwd_enabled=True, ldap_enabled=False)
    cookie = create_session(Principal(username="admin"))
    payload_segment = cookie.split(".")[0]
    padded = payload_segment + "=" * (-len(payload_segment) % 4)
    payload = json.loads(base64.urlsafe_b64decode(padded))
    assert "policy" in payload and isinstance(payload["policy"], str)


def test_validate_session_rejects_as_expired_once_the_policy_has_changed():
    """The real exploit scenario: a session issued while protection was off
    must stop being honored the moment an operator turns it on - EXPIRED,
    not INVALID, since this is a routine, intentional transition, not
    evidence of tampering."""
    cookie = create_session(Principal(username="admin"))  # issued under the autouse fixture's (False, False)
    with patch.object(
        session_mod, "get_setting_values_fresh",
        return_value={"SETPWD_enable_password": True, "LDAP_enabled": False},
    ):
        assert validate_session(cookie).status is SessionStatus.EXPIRED


def test_validate_session_accepts_when_the_policy_still_matches():
    """The common case: nothing changed, the session is still fully valid."""
    cookie = create_session(Principal(username="admin"))  # issued under (False, False)
    assert validate_session(cookie).status is SessionStatus.VALID


def test_a_payload_with_no_policy_claim_at_all_is_still_honored():
    """A session issued before this mechanism existed has no "policy" key
    at all - it must keep validating normally (bound only by its own exp)
    rather than being rejected outright, so deploying this fix doesn't
    force every already-signed-in visitor to re-authenticate immediately."""
    cookie = _signed_cookie(
        {"username": "admin", "roles": ["admin"], "iat": _now(), "exp": _now() + 3600},
        session_mod._require_secret(),
    )
    with patch.object(
        session_mod, "get_setting_values_fresh",
        return_value={"SETPWD_enable_password": True, "LDAP_enabled": True},
    ):
        assert validate_session(cookie).status is SessionStatus.VALID


def test_validate_session_fails_closed_when_the_current_policy_cannot_be_established():
    """If app.conf can't be read right now (most likely mid-rewrite during
    a settings save - the exact moment a policy change might be landing),
    the current policy is unknown. Falling back to a possibly-stale cached
    value here would risk comparing a should-now-be-invalid session's
    embedded fingerprint against yesterday's answer and finding a match -
    the same staleness this whole mechanism exists to close. A session
    carrying a policy claim must be rejected (EXPIRED, not silently
    treated as still matching) whenever the current policy can't be
    confirmed, not just when it's confirmed to differ."""
    cookie = create_session(Principal(username="admin"))  # issued under (False, False), carries a real "policy" claim
    with patch.object(
        session_mod, "get_setting_values_fresh",
        return_value={"SETPWD_enable_password": None, "LDAP_enabled": None},
    ):
        assert validate_session(cookie).status is SessionStatus.EXPIRED


# ---------------------------------------------------------------------------
# Request / response integration
# ---------------------------------------------------------------------------

def test_no_cookie_at_all_is_missing_not_invalid():
    """The ordinary logged-out case has its own, non-alerting status."""
    assert get_session_from_request(FakeRequest()).status is SessionStatus.MISSING


def test_empty_cookie_value_is_missing():
    """A present-but-empty cookie is treated as no credential offered."""
    assert get_session_from_request(
        FakeRequest(cookies={session_mod.SESSION_COOKIE_NAME: ""})
    ).status is SessionStatus.MISSING


def test_cookie_from_request_is_validated():
    """A real cookie on the request resolves to its validation result."""
    cookie = create_session(Principal(username="admin"))
    result = get_session_from_request(FakeRequest(cookies={session_mod.SESSION_COOKIE_NAME: cookie}))
    assert result.status is SessionStatus.VALID
    assert result.principal.username == "admin"


def test_forwarded_proto_is_trusted_only_from_a_loopback_peer():
    """X-Forwarded-Proto decides Secure only when the direct peer is the local proxy."""
    assert is_secure_request(FakeRequest(remote_addr="127.0.0.1", headers={"X-Forwarded-Proto": "https"})) is True
    assert is_secure_request(FakeRequest(remote_addr="::1", headers={"X-Forwarded-Proto": "https"})) is True
    assert is_secure_request(FakeRequest(remote_addr="127.0.0.1", headers={"X-Forwarded-Proto": "http"})) is False
    assert is_secure_request(FakeRequest(remote_addr="192.168.1.10", headers={"X-Forwarded-Proto": "https"})) is False


def test_without_forwarded_proto_secure_falls_back_to_the_raw_request_scheme():
    """No header at all means trust only what the WSGI layer itself saw."""
    assert is_secure_request(FakeRequest(remote_addr="127.0.0.1", is_secure=True)) is True
    assert is_secure_request(FakeRequest(remote_addr="127.0.0.1", is_secure=False)) is False
    assert is_secure_request(FakeRequest(remote_addr="192.168.1.10", is_secure=True)) is True


def test_issued_and_cleared_cookies_share_identical_attributes():
    """A Path/Secure/SameSite mismatch silently fails to clear a cookie in some browsers."""
    request = FakeRequest(remote_addr="127.0.0.1", headers={"X-Forwarded-Proto": "https"})

    issued = FakeResponse()
    set_session_cookie(issued, create_session(Principal(username="admin")), request)
    cleared = FakeResponse()
    clear_session(cleared, request)

    assert len(issued.calls) == 1 and len(cleared.calls) == 1
    issue_call, clear_call = issued.calls[0], cleared.calls[0]
    for attribute in ("key", "path", "httponly", "secure", "samesite"):
        assert issue_call[attribute] == clear_call[attribute], attribute
    assert issue_call["key"] == session_mod.SESSION_COOKIE_NAME
    assert issue_call["path"] == "/"
    assert issue_call["httponly"] is True
    assert issue_call["secure"] is True
    assert issue_call["samesite"] == "Strict"
    assert "domain" not in issue_call
    assert issue_call["max_age"] == session_mod.SESSION_LIFETIME_SECONDS
    assert clear_call["value"] == ""
    assert clear_call["max_age"] == 0


def test_issued_cookie_expiry_matches_the_signed_payload_exactly():
    """The cookie's own lifetime is not a second, independently chosen value."""
    request = FakeRequest()
    response = FakeResponse()
    cookie = create_session(Principal(username="admin"))
    set_session_cookie(response, cookie, request)

    payload_segment = cookie.split(".")[0]
    padded = payload_segment + "=" * (-len(payload_segment) % 4)
    payload = json.loads(base64.urlsafe_b64decode(padded))
    assert response.calls[0]["max_age"] == payload["exp"] - payload["iat"]


def test_insecure_request_does_not_get_a_secure_cookie():
    """Secure is driven by the per-request proxy-trust rule, not hardcoded."""
    response = FakeResponse()
    set_session_cookie(response, create_session(Principal(username="admin")), FakeRequest())
    assert response.calls[0]["secure"] is False


# ---------------------------------------------------------------------------
# Secret lifecycle
# ---------------------------------------------------------------------------

def test_secret_file_is_created_with_owner_only_permissions(tmp_path):
    """A freshly generated secret is 0600 and exactly 64 hex characters."""
    path = tmp_path / "generated_secret"
    secret = load_session_secret(path=str(path), force_reload=True)
    assert len(secret) == 32
    raw = path.read_text()
    assert len(raw) == 64
    bytes.fromhex(raw)
    assert stat.S_IMODE(path.stat().st_mode) == 0o600


def test_existing_secret_file_is_reused_not_regenerated(tmp_path):
    """A second load returns the persisted value rather than a new one."""
    path = tmp_path / "reused_secret"
    first = load_session_secret(path=str(path), force_reload=True)
    second = load_session_secret(path=str(path), force_reload=True)
    assert first == second


def test_publication_leaves_no_temporary_files_behind(tmp_path):
    """The same-directory temp file used to publish atomically is always removed."""
    path = tmp_path / "clean_secret"
    load_session_secret(path=str(path), force_reload=True)
    assert _temp_leftovers(tmp_path) == []


def test_one_trailing_newline_is_tolerated(tmp_path):
    """An editor's trailing newline is not corruption."""
    path = tmp_path / "newline_secret"
    path.write_text(VALID_HEX_A + "\n")
    assert load_session_secret(path=str(path), force_reload=True) == bytes.fromhex(VALID_HEX_A)


@pytest.mark.parametrize("contents", [
    "",
    "\n",
    "a" * 63,
    "a" * 65,
    "a" * 62 + "zz",
    "a" * 32 + " " + "a" * 31,
    VALID_HEX_A + "\n\n",
    "a" * 30,
])
def test_malformed_existing_secret_file_fails_closed(tmp_path, contents):
    """A malformed file is a hard error, never a silently regenerated replacement."""
    path = tmp_path / "malformed_secret"
    path.write_text(contents)
    with pytest.raises(SessionSecretError):
        load_session_secret(path=str(path), force_reload=True)
    assert path.read_text() == contents


def test_unreadable_existing_secret_file_fails_closed(tmp_path):
    """Permissions that hide an existing secret must not be papered over."""
    if os.geteuid() == 0:
        pytest.skip("root bypasses file permission checks")
    path = tmp_path / "unreadable_secret"
    path.write_text(VALID_HEX_A)
    path.chmod(0o000)
    try:
        with pytest.raises(SessionSecretError):
            load_session_secret(path=str(path), force_reload=True)
    finally:
        path.chmod(0o600)


def test_loose_permissions_warn_but_do_not_block_startup(tmp_path, monkeypatch):
    """Permission bits are not reliably preserved on every volume type."""
    path = tmp_path / "loose_secret"
    path.write_text(VALID_HEX_A)
    path.chmod(0o644)
    logged = []
    monkeypatch.setattr(session_mod, "mylog", lambda level, message: logged.append((level, message)))
    assert load_session_secret(path=str(path), force_reload=True) == bytes.fromhex(VALID_HEX_A)
    assert any(level == "minimal" for level, _ in logged)


def test_secret_value_is_never_logged(tmp_path, monkeypatch):
    """No log line at any level may contain the secret itself."""
    path = tmp_path / "logged_secret"
    logged = []
    monkeypatch.setattr(session_mod, "mylog", lambda level, message: logged.append((level, message)))
    secret = load_session_secret(path=str(path), force_reload=True)
    flat = " ".join(str(part) for _, message in logged for part in message)
    assert secret.hex() not in flat


# ---------------------------------------------------------------------------
# Env-var override
# ---------------------------------------------------------------------------

def test_env_override_wins_outright_and_never_touches_the_file(tmp_path, monkeypatch):
    """An explicitly set override is used as-is; the file is neither read nor written."""
    path = tmp_path / "unused_secret"
    monkeypatch.setenv("AUTH_SESSION_SECRET", VALID_HEX_B)
    assert load_session_secret(path=str(path), force_reload=True) == bytes.fromhex(VALID_HEX_B)
    assert not path.exists()


@pytest.mark.parametrize("bad_override", ["", "   ", "short", "a" * 63, "z" * 64, VALID_HEX_A + " "])
def test_invalid_env_override_fails_closed(tmp_path, monkeypatch, bad_override):
    """A set-but-unusable override is a configuration error, not a silent fallback."""
    path = tmp_path / "fallback_secret"
    monkeypatch.setenv("AUTH_SESSION_SECRET", bad_override)
    with pytest.raises(SessionSecretError):
        load_session_secret(path=str(path), force_reload=True)
    assert not path.exists()


# ---------------------------------------------------------------------------
# Concurrent first-start publication
# ---------------------------------------------------------------------------

def test_concurrent_publication_never_yields_a_partial_secret(tmp_path):
    """Both racers end up trusting the same, fully written secret."""
    path = tmp_path / "raced_secret"
    barrier = threading.Barrier(8)
    results = []
    errors = []

    def publish():
        """Wait at the barrier with every other racer, then attempt the real publish."""
        barrier.wait()
        try:
            results.append(session_mod._publish_secret_file(str(path)))
        except Exception as exc:  # noqa: BLE001 - re-raised below via `errors`
            errors.append(exc)

    threads = [threading.Thread(target=publish) for _ in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert errors == []
    assert len(results) == 8
    on_disk = path.read_text()
    assert len(on_disk) == 64
    for value in results:
        assert len(value) == 32
        assert value == bytes.fromhex(on_disk)
    assert _temp_leftovers(tmp_path) == []


def test_losing_the_publish_race_reads_the_winners_complete_value(tmp_path):
    """The hard-link publish means a loser can only ever see complete content."""
    path = tmp_path / "preexisting_secret"
    path.write_text(VALID_HEX_A)
    assert session_mod._publish_secret_file(str(path)) == bytes.fromhex(VALID_HEX_A)
    assert path.read_text() == VALID_HEX_A


def test_a_filesystem_without_hard_link_support_fails_closed_with_an_actionable_message(tmp_path, monkeypatch):
    """EPERM/EXDEV/ENOSYS from os.link() (a CIFS/SMB-mounted config dir, a real
    deployment shape for this project's NAS users) is a real, actionable
    deployment problem - not something to retry or let escape as a bare,
    confusing OSError."""
    path = tmp_path / "unsupported_fs_secret"

    def fake_link(_src, _dst):
        """Simulate a filesystem that doesn't support hard links."""
        raise OSError(errno.EPERM, "Operation not permitted")

    monkeypatch.setattr(session_mod.os, "link", fake_link)

    with pytest.raises(SessionSecretError, match="hard link"):
        session_mod._publish_secret_file(str(path))
    assert not path.exists()
    assert _temp_leftovers(tmp_path) == []


def test_mkstemp_failure_is_wrapped_as_session_secret_error(tmp_path, monkeypatch):
    """A disk-full/permission failure creating the temp file must surface as
    SessionSecretError (what _configure_after_settings_ready() catches), not
    a bare OSError that crashes the whole startup path."""
    path = tmp_path / "mkstemp_fails_secret"

    def fake_mkstemp(*_args, **_kwargs):
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(session_mod.tempfile, "mkstemp", fake_mkstemp)

    with pytest.raises(SessionSecretError):
        session_mod._publish_secret_file(str(path))
    assert not path.exists()


@pytest.mark.parametrize("failing_call", ["fsync", "chmod"])
def test_write_phase_failure_is_wrapped_as_session_secret_error(tmp_path, monkeypatch, failing_call):
    """fsync (disk full mid-write) and chmod (permission denied) both run
    before the atomic hard-link publish - either failing must also surface
    as SessionSecretError, and must still leave no temp file behind."""
    path = tmp_path / "write_phase_fails_secret"

    def fake_failing_call(*_args, **_kwargs):
        raise OSError(errno.EIO, "Simulated I/O error")

    monkeypatch.setattr(session_mod.os, failing_call, fake_failing_call)

    with pytest.raises(SessionSecretError):
        session_mod._publish_secret_file(str(path))
    assert not path.exists()
    assert _temp_leftovers(tmp_path) == []


def test_require_secret_refuses_to_load_lazily(monkeypatch):
    """Nothing on the request path may generate or read the secret on demand."""
    session_mod._session_secret = None
    with pytest.raises(SessionSecretError):
        session_mod._require_secret()
