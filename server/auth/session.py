"""
Signed, stateless browser sessions for the NetAlertX API.

A session is a single cookie whose value is ``base64url(payload) + "." +
base64url(HMAC-SHA256(payload))``.  Nothing is stored server-side, so a
session cannot be revoked individually - it stops being accepted when its
embedded ``exp`` passes or when the signing secret is rotated.

The signing key is deliberately **not** ``API_TOKEN`` and never goes through
``ccd()``/``table_settings.json``/GraphQL: ``API_TOKEN`` is a user-visible,
UI-generatable, cross-node-shared value, so signing browser sessions with it
would let anyone who has ever seen one sync node's token forge an admin
session cookie.  The key lives in its own file next to ``app.conf`` instead
(``configPath/auth_session_secret``), or comes from the optional
``AUTH_SESSION_SECRET`` environment override.

This module imports no web framework.  The request and response objects it
accepts are duck-typed (``request.cookies``/``request.headers``/
``request.remote_addr``/``request.is_secure`` and ``response.set_cookie``),
which keeps the whole signing/validation contract unit-testable without a
request context.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
import os
import secrets
import stat
import tempfile
from dataclasses import dataclass
from enum import Enum
from typing import Optional

from const import configPath
from helper import get_setting_values_fresh
from logger import mylog
from utils.datetime_utils import timeNowUTC

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

#: Cookie name, defined once and shared by issuance, validation and clearing.
SESSION_COOKIE_NAME = "netalertx_session"

#: Lifetime embedded in every issued session, and the cookie's own Max-Age.
SESSION_LIFETIME_SECONDS = 24 * 60 * 60

#: Upper bound a *received* payload's own lifetime may claim.  A longer one is
#: treated as malformed rather than honoured - this server never issues one.
MAX_SESSION_LIFETIME_SECONDS = 7 * 24 * 60 * 60

#: How far ahead of "now" a payload may claim to have been issued, so a small
#: clock drift between writer and reader doesn't invalidate a good session.
CLOCK_SKEW_ALLOWANCE_SECONDS = 60

#: File name of the signing secret, stored beside app.conf under configPath.
SECRET_FILE_NAME = "auth_session_secret"

#: Optional override; when set it wins outright and the file is never used.
SECRET_ENV_VARIABLE = "AUTH_SESSION_SECRET"

#: secrets.token_hex(32) - 64 hex characters decoding to 32 bytes.
SECRET_BYTE_LENGTH = 32
SECRET_HEX_LENGTH = SECRET_BYTE_LENGTH * 2

#: Direct peers whose X-Forwarded-* headers may be believed.  Same trusted
#: local-proxy set the login rate limiter already uses for X-Forwarded-For.
TRUSTED_LOCAL_PROXIES = frozenset({"127.0.0.1", "::1"})

#: The single identity this application recognises.  Every session issued
#: anywhere is for this username; nothing lets a caller choose another one.
ADMIN_USERNAME = "admin"

_REQUIRED_PAYLOAD_KEYS = frozenset({"username", "roles", "iat", "exp"})

#: Present on every session issued since this policy-binding mechanism was
#: added; absent on one issued before it. Not in _REQUIRED_PAYLOAD_KEYS -
#: see _principal_from_payload()'s own comment for why a payload must be
#: valid either with or without it.
_OPTIONAL_PAYLOAD_KEYS = frozenset({"policy"})

#: Populated once at startup by load_session_secret(); never loaded lazily.
_session_secret: Optional[bytes] = None


class SessionSecretError(RuntimeError):
    """Raised when the session signing secret is absent, unreadable or malformed."""


# ---------------------------------------------------------------------------
# Contract types
# ---------------------------------------------------------------------------

class SessionStatus(Enum):
    """Outcome of looking at a session credential.

    ``MISSING`` and ``EXPIRED`` are routine and must not be treated as
    suspicious; ``INVALID`` means the value was present but did not verify.
    """

    VALID = "valid"
    MISSING = "missing"
    EXPIRED = "expired"
    INVALID = "invalid"


@dataclass(frozen=True)
class Principal:
    """Who a session belongs to.

    ``roles`` is carried in the signed payload today without anything reading
    it, so a later role check can be added without changing the wire format
    or invalidating already-issued sessions.
    """

    username: str
    roles: tuple[str, ...] = (ADMIN_USERNAME,)


@dataclass(frozen=True)
class SessionResult:
    """A :class:`SessionStatus` plus the :class:`Principal` it resolved to, if any."""

    status: SessionStatus
    principal: Optional[Principal] = None


def admin_principal() -> Principal:
    """Return the one identity every session this application issues is for."""
    return Principal(username=ADMIN_USERNAME)


# ---------------------------------------------------------------------------
# Secret lifecycle
# ---------------------------------------------------------------------------

def secret_file_path() -> str:
    """Return the on-disk path of the session signing secret."""
    return os.path.join(configPath, SECRET_FILE_NAME)


def _parse_secret_hex(raw: str, source: str) -> bytes:
    """Validate *raw* as exactly 64 hex characters and return its 32 bytes.

    One trailing newline is tolerated; anything else (wrong length, embedded
    whitespace, non-hex characters) is a hard error naming *source*.
    """
    candidate = raw[:-1] if raw.endswith("\n") else raw

    if len(candidate) != SECRET_HEX_LENGTH:
        raise SessionSecretError(
            f"{source} must contain exactly {SECRET_HEX_LENGTH} hexadecimal characters "
            f"(found {len(candidate)})"
        )
    if any(character.isspace() for character in candidate):
        raise SessionSecretError(f"{source} contains whitespace")
    try:
        return bytes.fromhex(candidate)
    except ValueError as error:
        raise SessionSecretError(f"{source} is not valid hexadecimal") from error


def _warn_on_loose_permissions(path: str) -> None:
    """Log a warning when *path* is readable beyond its owner.

    Deliberately not a startup blocker: permission bits are not reliably
    preserved across every volume/bind-mount type this app is deployed on,
    and refusing to start would risk bricking a deployment over something the
    operator may not be able to change from inside the container.
    """
    mode = stat.S_IMODE(os.stat(path).st_mode)
    if mode & 0o077:
        mylog("minimal", [
            f"[auth.session] {path} is readable beyond its owner (mode {oct(mode)}). "
            "Restrict it to 0600."
        ])


def _load_existing_secret(path: str) -> Optional[bytes]:
    """Return the secret stored at *path*, or ``None`` when the file is absent.

    An existing file that cannot be read or does not match the expected
    format raises :class:`SessionSecretError` rather than being replaced -
    silently regenerating would invalidate every outstanding session without
    anyone deciding to do that.
    """
    try:
        with open(path, "r", encoding="utf-8") as handle:
            raw = handle.read()
    except FileNotFoundError:
        return None
    except UnicodeDecodeError as error:
        raise SessionSecretError(f"secret file {path} is not valid UTF-8 text") from error
    except OSError as error:
        raise SessionSecretError(f"secret file {path} exists but could not be read: {error}") from error

    _warn_on_loose_permissions(path)
    return _parse_secret_hex(raw, f"secret file {path}")


def _publish_secret_file(path: str) -> bytes:
    """Generate a secret and publish it at *path* without a torn-read window.

    The value is written, flushed and fsynced to a temporary file in the same
    directory, chmod'ed to 0600, and only then given its final name via a hard
    link.  ``os.link`` fails if the name already exists, so a concurrent
    starter either wins the link or reads the winner's file - and because the
    content was complete before the name became visible, a loser can never
    observe a partial value.
    """
    directory = os.path.dirname(path) or "."
    secret_hex = secrets.token_hex(SECRET_BYTE_LENGTH)

    try:
        handle_fd, tmp_path = tempfile.mkstemp(prefix=f".{SECRET_FILE_NAME}.tmp-", dir=directory)
    except OSError as e:
        raise SessionSecretError(
            f"could not create a temporary file to publish the session signing secret in {directory}: {e}"
        ) from e

    try:
        try:
            with os.fdopen(handle_fd, "w", encoding="utf-8") as handle:
                handle.write(secret_hex)
                handle.flush()
                os.fsync(handle.fileno())
            os.chmod(tmp_path, 0o600)
        except OSError as e:
            raise SessionSecretError(
                f"could not write the session signing secret to {tmp_path}: {e}"
            ) from e

        try:
            os.link(tmp_path, path)
        except FileExistsError:
            existing = _load_existing_secret(path)
            if existing is None:
                raise SessionSecretError(
                    f"secret file {path} disappeared while another process was publishing it"
                )
            mylog("verbose", ["[auth.session] Reusing the session signing secret published by another starter"])
            return existing
        except OSError as e:
            # Anything other than FileExistsError here (EPERM/EXDEV/ENOSYS
            # are the realistic ones) means this filesystem doesn't support
            # hard links at all - a real, actionable deployment problem
            # (a CIFS/SMB-mounted config directory is the common case for
            # this project's NAS users), not something to retry or paper
            # over. No narrower exception type exists for this - os.link()
            # raises a bare OSError for all of these.
            raise SessionSecretError(
                f"could not publish the session signing secret at {path}: {e}. "
                "This directory's filesystem may not support hard links "
                "(e.g. some CIFS/SMB mounts) - auth_session_secret must live "
                "on a filesystem that does."
            ) from e
    finally:
        try:
            os.unlink(tmp_path)
        except FileNotFoundError:
            pass

    mylog("verbose", [f"[auth.session] Generated a new session signing secret at {path}"])
    return bytes.fromhex(secret_hex)


def load_session_secret(path: Optional[str] = None, force_reload: bool = False) -> bytes:
    """Resolve and cache the session signing secret, for use at process startup.

    Precedence is explicit: a non-``None`` ``AUTH_SESSION_SECRET`` environment
    variable wins outright and is validated exactly like the file (a set-but-
    unusable value is a configuration error, never a silent fallback); with no
    override, an existing secret file is read, and only a genuinely absent one
    is generated.
    """
    global _session_secret

    if _session_secret is not None and not force_reload:
        return _session_secret

    override = os.environ.get(SECRET_ENV_VARIABLE)
    if override is not None:
        _session_secret = _parse_secret_hex(override, f"the {SECRET_ENV_VARIABLE} environment variable")
        mylog("verbose", [f"[auth.session] Using the {SECRET_ENV_VARIABLE} environment override"])
        return _session_secret

    secret_path = path or secret_file_path()
    existing = _load_existing_secret(secret_path)
    _session_secret = existing if existing is not None else _publish_secret_file(secret_path)
    return _session_secret


def _require_secret() -> bytes:
    """Return the already-loaded signing secret, or fail loudly.

    Never loads the secret on demand - nothing on the request path may create
    or read it, so a startup that skipped :func:`load_session_secret` is a
    visible error rather than a first-request side effect.
    """
    if _session_secret is None:
        raise SessionSecretError(
            "The session signing secret has not been loaded. load_session_secret() must run at startup."
        )
    return _session_secret


# ---------------------------------------------------------------------------
# Cookie wire format
# ---------------------------------------------------------------------------

def _now_epoch() -> int:
    """Return the current UTC time as whole seconds since the epoch."""
    return int(timeNowUTC(as_string=False).timestamp())


def _b64url_encode(raw: bytes) -> str:
    """base64url-encode *raw* with padding stripped (cookie-value safe)."""
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _b64url_decode(segment: str) -> bytes:
    """Decode a padding-stripped base64url *segment* back to bytes."""
    padded = segment + "=" * (-len(segment) % 4)
    return base64.urlsafe_b64decode(padded)


def _policy_fingerprint() -> str:
    """Return a short fingerprint of the password/LDAP protection policy
    in effect right now, for use at session *issuance*.

    get_setting_values_fresh() (not get_setting_value(), and not two
    separate calls) is what makes this both instant (no main-loop-cycle
    lag) and internally consistent (both settings read from the same
    app.conf snapshot) - see that function's own docstring in helper.py.
    Its cache fallback on a read failure is acceptable here: issuing a
    session with an occasionally-stale fingerprint only means it might be
    invalidated a little sooner or later than ideal, not a security
    problem - see _policy_fingerprint_or_none()'s own docstring for why
    *validation* needs the stricter, no-fallback variant instead.
    """
    values = get_setting_values_fresh(
        ["SETPWD_enable_password", "LDAP_enabled"],
        defaults={"SETPWD_enable_password": False, "LDAP_enabled": False},
        use_cache=False,
    )
    return f"{int(bool(values['SETPWD_enable_password']))}{int(bool(values['LDAP_enabled']))}"


def _policy_fingerprint_or_none() -> Optional[str]:
    """Return the current policy fingerprint, or None if it can't be
    established right now - for use at session *validation*.

    validate_session() rejects a session whose embedded fingerprint no
    longer matches this - otherwise a session issued while protection was
    off would keep its full admin authority for its entire remaining
    lifetime even after an operator turns protection on. Using
    get_setting_values_fresh()'s default cache fallback here would
    undermine exactly that: a direct app.conf read failure is most likely
    during the narrow window app.conf is actually being rewritten (a
    settings save in progress - the same scenario that function's own
    docstring names), and the cache it would fall back to is the
    *pre-save* snapshot - i.e. stale in exactly the direction that could
    make a should-now-be-invalid session's embedded fingerprint still
    match. fallback_to_cache=False means a None here instead, so
    validate_session() can fail closed rather than guess the policy
    still matches.

    This only affects a genuine read failure, not a key that's simply
    never been written to app.conf (the normal state for LDAP_enabled on
    an install that's never touched LDAP settings) - get_setting_values_fresh()
    still resolves that case to its real registered default regardless of
    fallback_to_cache, so this never returns None just because a setting
    was never saved.

    use_cache=False matters here for the same reason: a key that's absent
    from app.conf falls through to get_setting_value(), and that call's
    own SETTINGS_SECONDARYCACHE can still be holding whatever this key's
    value was *before* an operator removed its line from app.conf
    entirely - use_cache=True would return that stale cached value
    instead of the key's real, current registered default. Confirmed live:
    without this, LDAP_enabled cached as True from an earlier read stays
    True after the line is deleted from app.conf, even though
    conf.mySettings (refreshed every main-loop cycle) already correctly
    reflects the registered default of False.
    """
    values = get_setting_values_fresh(["SETPWD_enable_password", "LDAP_enabled"], use_cache=False, fallback_to_cache=False)
    if values["SETPWD_enable_password"] is None or values["LDAP_enabled"] is None:
        return None
    return f"{int(bool(values['SETPWD_enable_password']))}{int(bool(values['LDAP_enabled']))}"


def create_session(principal: Principal) -> str:
    """Return a signed cookie value carrying *principal*, a fixed expiry,
    and the protection policy fingerprint in effect right now."""
    secret = _require_secret()
    issued_at = _now_epoch()
    payload = {
        "username": principal.username,
        "roles": list(principal.roles),
        "iat": issued_at,
        "exp": issued_at + SESSION_LIFETIME_SECONDS,
        "policy": _policy_fingerprint(),
    }
    payload_bytes = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
    signature = hmac.new(secret, payload_bytes, hashlib.sha256).digest()
    return f"{_b64url_encode(payload_bytes)}.{_b64url_encode(signature)}"


def _principal_from_payload(payload) -> Optional[Principal]:
    """Return the :class:`Principal` *payload* describes, or ``None`` if malformed.

    Guards against this server's own future encoding bugs - an attacker cannot
    reach this function at all, since a tampered payload fails the signature
    check first.

    The key-set check accepts a payload with or without the optional
    "policy" key (present on every session issued since the policy-binding
    mechanism was added; absent on one issued before it - see
    validate_session()'s own handling of that) but still rejects any other
    unrecognised key, same as before.
    """
    if not isinstance(payload, dict):
        return None
    payload_keys = set(payload)
    if not payload_keys.issuperset(_REQUIRED_PAYLOAD_KEYS):
        return None
    if payload_keys - _REQUIRED_PAYLOAD_KEYS - _OPTIONAL_PAYLOAD_KEYS:
        return None
    if "policy" in payload and (not isinstance(payload["policy"], str) or not payload["policy"]):
        return None

    username = payload["username"]
    roles = payload["roles"]
    issued_at = payload["iat"]
    expires_at = payload["exp"]

    if not isinstance(username, str) or not username:
        return None
    if not isinstance(roles, list) or not roles:
        return None
    if any(not isinstance(role, str) or not role for role in roles):
        return None
    if isinstance(issued_at, bool) or isinstance(expires_at, bool):
        return None
    if not isinstance(issued_at, int) or not isinstance(expires_at, int):
        return None
    if expires_at <= issued_at or expires_at - issued_at > MAX_SESSION_LIFETIME_SECONDS:
        return None
    if issued_at > _now_epoch() + CLOCK_SKEW_ALLOWANCE_SECONDS:
        return None

    return Principal(username=username, roles=tuple(roles))


def validate_session(cookie_value: str) -> SessionResult:
    """Verify *cookie_value* and report what it is.

    The signature is checked against the raw payload bytes *before* anything
    is parsed, so a malformed or tampered value is rejected without ever
    reaching JSON parsing.  ``EXPIRED`` is reserved strictly for a payload
    that verified and validated but is past its own ``exp``.
    """
    invalid = SessionResult(status=SessionStatus.INVALID)

    if not isinstance(cookie_value, str) or not cookie_value:
        return invalid

    segments = cookie_value.split(".")
    if len(segments) != 2:
        return invalid

    try:
        payload_bytes = _b64url_decode(segments[0])
        signature = _b64url_decode(segments[1])
    except (binascii.Error, ValueError):
        return invalid

    expected_signature = hmac.new(_require_secret(), payload_bytes, hashlib.sha256).digest()
    if not hmac.compare_digest(expected_signature, signature):
        return invalid

    try:
        payload = json.loads(payload_bytes.decode("utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError, ValueError):
        return invalid

    principal = _principal_from_payload(payload)
    if principal is None:
        return invalid

    if payload["exp"] <= _now_epoch():
        return SessionResult(status=SessionStatus.EXPIRED)

    # A session issued under a since-changed protection policy must stop
    # being honored - EXPIRED, not INVALID, since this is a routine,
    # intentional operator action (enabling/disabling password or LDAP
    # protection), not evidence of tampering. A payload with no "policy"
    # claim at all predates this mechanism - skip the check rather than
    # reject it outright, so it keeps validating normally until its own
    # exp, instead of every already-issued session suddenly failing the
    # instant this code ships.
    payload_policy = payload.get("policy")
    if payload_policy is not None:
        current_policy = _policy_fingerprint_or_none()
        # None means the current policy couldn't be established right now
        # (see _policy_fingerprint_or_none()'s own docstring) - fail closed
        # rather than silently treat "unknown" as "unchanged".
        if current_policy is None or payload_policy != current_policy:
            return SessionResult(status=SessionStatus.EXPIRED)

    return SessionResult(status=SessionStatus.VALID, principal=principal)


# ---------------------------------------------------------------------------
# Request / response helpers
# ---------------------------------------------------------------------------

def is_secure_request(request) -> bool:
    """Return whether the *external* client reached this app over HTTPS.

    ``request.is_secure`` only reflects the scheme of the hop Python itself
    saw, which behind the bundled nginx is always plain HTTP regardless of
    what the browser used.  ``X-Forwarded-Proto`` is therefore believed, but
    only when the direct peer is the local proxy - an arbitrary client
    claiming that header is ignored.
    """
    remote_addr = (getattr(request, "remote_addr", "") or "").strip()
    if remote_addr in TRUSTED_LOCAL_PROXIES:
        forwarded_proto = (request.headers.get("X-Forwarded-Proto", "") or "").strip()
        if forwarded_proto:
            return forwarded_proto.split(",")[0].strip().lower() == "https"
    return bool(getattr(request, "is_secure", False))


def _session_cookie_kwargs(secure: bool, max_age: int) -> dict:
    """Return the one definition of the session cookie's attributes.

    Issuance and clearing both build from this - a mismatch on Path, Secure or
    SameSite between the two silently fails to clear the cookie in some
    browsers.  ``Domain`` is deliberately omitted (host-only).
    """
    return {
        "path": "/",
        "httponly": True,
        "secure": secure,
        "samesite": "Strict",
        "max_age": max_age,
    }


def set_session_cookie(response, cookie_value: str, request) -> None:
    """Attach *cookie_value* to *response* as this app's session cookie."""
    response.set_cookie(
        SESSION_COOKIE_NAME,
        cookie_value,
        **_session_cookie_kwargs(is_secure_request(request), SESSION_LIFETIME_SECONDS),
    )


def clear_session(response, request) -> None:
    """Expire this browser's own session cookie on *response*.

    Clears one browser's copy only - the signed value itself stays verifiable
    until its embedded expiry passes or the signing secret is rotated, because
    there is no server-side session record to delete.
    """
    response.set_cookie(
        SESSION_COOKIE_NAME,
        "",
        **_session_cookie_kwargs(is_secure_request(request), 0),
    )


def get_session_from_request(request) -> SessionResult:
    """Return the :class:`SessionResult` for *request*'s session cookie.

    A request with no cookie at all reports ``MISSING`` rather than
    ``INVALID``, so a caller that only wants to ask "is anyone signed in"
    doesn't have to treat an ordinary logged-out visit as suspicious.
    """
    cookie_value = request.cookies.get(SESSION_COOKIE_NAME, "")
    if not cookie_value:
        return SessionResult(status=SessionStatus.MISSING)
    return validate_session(cookie_value)
