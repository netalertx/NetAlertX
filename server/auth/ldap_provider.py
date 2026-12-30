"""
LDAP authentication provider for NetAlertX.

Uses the *search-then-bind* pattern which is compatible with both OpenLDAP and
Microsoft Active Directory:

1. Connect to the LDAP server (optionally over TLS/StartTLS).
2. Bind with a read-only service account (``LDAP_bind_dn`` / ``LDAP_bind_password``).
3. Search for the user entry whose ``LDAP_user_filter`` matches *username*.
4. Re-bind as that user with the supplied *password*.
5. A successful re-bind means the credentials are valid.

Configuration settings (via NetAlertX plugin ``auth_ldap``)
-------------------------------------------------------------
- ``LDAP_server``              – hostname or IP of the LDAP/AD server
- ``LDAP_port``                – default 389 (636 for LDAPS)
- ``LDAP_use_ssl``             – True → LDAPS (port 636), False → plain / StartTLS
- ``LDAP_use_start_tls``       – True → issue StartTLS on a plain-text connection
- ``LDAP_bind_dn``             – service-account DN for the initial search bind
- ``LDAP_bind_password``       – service-account password
- ``LDAP_base_dn``             – base DN for the user search
- ``LDAP_user_filter``         – search filter template; ``{username}`` is replaced at
                                 runtime.  Examples:
                                 OpenLDAP : ``(uid={username})``
                                 Active Directory: ``(sAMAccountName={username})``
- ``LDAP_username_attribute``  – attribute that holds the login name (default ``uid``)
"""

from __future__ import annotations

import re
import ssl
import threading
import time
from typing import Optional

from helper import get_setting_values_fresh
from logger import mylog, sanitize_for_log
from auth.base import AuthProvider, AuthResult

try:
    import ldap3
except ImportError:
    ldap3 = None


# ---------------------------------------------------------------------------
# LDAP filter escaping (RFC 4515)
# ---------------------------------------------------------------------------

_LDAP_ESCAPE_RE = re.compile(r'[\\*()\x00/]')
_LDAP_ESCAPE_MAP = {
    '\\': r'\5c',
    '*': r'\2a',
    '(': r'\28',
    ')': r'\29',
    '\x00': r'\00',
    '/': r'\2f',
}


def _escape_ldap_filter(value: str) -> str:
    """Escape special characters in an LDAP filter value (RFC 4515 §4)."""
    return _LDAP_ESCAPE_RE.sub(lambda m: _LDAP_ESCAPE_MAP[m.group(0)], value)


# ---------------------------------------------------------------------------
# DN value escaping (RFC 4514)
# ---------------------------------------------------------------------------

_DN_ESCAPE_RE = re.compile(r'[,+\"\\<>;#=]')


def _escape_dn_value(value: str) -> str:
    """Escape special characters in an LDAP DN attribute value (RFC 4514 Section 2.4)."""
    escaped = _DN_ESCAPE_RE.sub(lambda m: '\\' + m.group(0), value)
    if escaped.startswith(' '):
        escaped = '\\ ' + escaped[1:]
    if escaped.endswith(' ') and not escaped.endswith('\\ '):
        escaped = escaped[:-1] + '\\ '
    if escaped.startswith('#'):
        escaped = '\\#' + escaped[1:]
    return escaped


_MAX_CONCURRENT_LDAP_WORKERS = 8
_ldap_worker_semaphore = threading.BoundedSemaphore(_MAX_CONCURRENT_LDAP_WORKERS)


class LdapProvider(AuthProvider):
    """Authenticate against an LDAP / Active Directory server."""

    name = "ldap"
    USER_NOT_FOUND = "User not found"

    # ------------------------------------------------------------------
    # Public interface
    # ------------------------------------------------------------------

    def authenticate(self, username: str, password: str) -> AuthResult:
        """Authenticate *username* and *password* against the configured LDAP/AD server."""
        if not username or not password:
            return AuthResult.fail(self.name, "Username and password are required")

        if ldap3 is None:
            mylog("none", ["[auth.ldap] ldap3 package is not installed"])
            return AuthResult.fail(self.name, "LDAP library not available")

        cfg = self._read_config()
        if not cfg.get("server"):
            return AuthResult.fail(self.name, "LDAP server not configured")

        if not cfg["use_ssl"] and not cfg["use_start_tls"]:
            mylog(
                "minimal",
                [
                    "[auth.ldap] WARNING: Neither LDAPS nor StartTLS is enabled. "
                    "Credentials will be sent in cleartext."
                ],
            )

        total_timeout = float(cfg.get("total_timeout", 10))
        deadline = time.monotonic() + total_timeout

        sem = _ldap_worker_semaphore
        if not sem.acquire(blocking=False):
            exc = TimeoutError("LDAP authentication worker capacity exhausted")
            mylog("none", [f"[auth.ldap] Unexpected error for user '{sanitize_for_log(username)}': {exc}"])
            raise exc

        result_box: dict[str, object] = {}
        done = threading.Event()

        def _worker() -> None:
            """Run LDAP authentication on a background thread and release its worker slot on exit."""
            try:
                result_box["result"] = self._authenticate_with_ldap(
                    ldap3, cfg, username, password, deadline
                )
            except BaseException as exc:  # noqa: BLE001
                result_box["error"] = exc
            finally:
                done.set()
                sem.release()

        worker = threading.Thread(target=_worker, name="ldap-auth-worker", daemon=True)
        try:
            worker.start()
        except BaseException:
            sem.release()
            raise

        if not done.wait(timeout=total_timeout):
            exc = TimeoutError(f"LDAP authentication deadline exceeded ({total_timeout:.1f}s)")
            mylog("none", [f"[auth.ldap] Unexpected error for user '{sanitize_for_log(username)}': {exc}"])
            raise exc

        if "error" in result_box:
            err = result_box["error"]
            mylog("none", [f"[auth.ldap] Unexpected error for user '{sanitize_for_log(username)}': {err}"])
            raise err  # type: ignore[misc]

        return result_box["result"]  # type: ignore[return-value]

    # ------------------------------------------------------------------
    # Private helpers
    # ------------------------------------------------------------------

    def _authenticate_with_ldap(
        self, ldap3, cfg: dict, username: str, password: str, deadline: float
    ) -> AuthResult:
        """Execute LDAP server connect, DN resolution, and user bind within *deadline*."""
        server_obj = self._get_server_obj(ldap3, cfg, deadline=deadline)

        if cfg.get("direct_bind_format"):
            safe_username = _escape_dn_value(username)
            user_dn = cfg["direct_bind_format"].replace("{username}", safe_username)
        else:
            user_dn = self._resolve_user_dn(ldap3, server_obj, cfg, username, deadline=deadline)

        if user_dn is None:
            return AuthResult.fail(self.name, self.USER_NOT_FOUND)

        self._remaining_budget(deadline, cfg["timeout"])
        return self._bind_as_user(ldap3, server_obj, cfg, user_dn, username, password, deadline=deadline)

    def _remaining_budget(self, deadline: Optional[float], default_timeout: int) -> int:
        """Return remaining whole seconds before *deadline*, raising ``TimeoutError`` if under 1s."""
        if deadline is None:
            return int(default_timeout)
        remaining = deadline - time.monotonic()
        whole_remaining = int(remaining)
        if whole_remaining < 1:
            raise TimeoutError("LDAP authentication deadline exceeded")
        return min(int(default_timeout), whole_remaining)

    def _apply_socket_timeout(self, conn, timeout_seconds: int) -> None:
        """Update ``conn.receive_timeout`` and the open underlying socket timeout when available."""
        conn.receive_timeout = timeout_seconds
        sock = getattr(conn, "socket", None)
        if sock is not None and hasattr(sock, "settimeout"):
            try:
                sock.settimeout(timeout_seconds)
            except OSError:
                pass

    def _get_server_obj(self, ldap3, cfg: dict, deadline: Optional[float] = None):
        """Build an ``ldap3.Server`` configured with TLS settings from *cfg*."""
        tls_obj = None
        if cfg["use_ssl"] or cfg["use_start_tls"]:
            validate = ssl.CERT_REQUIRED if cfg.get("tls_verify_cert", True) else ssl.CERT_NONE
            ca_certs_file = cfg.get("ca_cert_path") if cfg.get("ca_cert_path") else None
            tls_obj = ldap3.Tls(validate=validate, ca_certs_file=ca_certs_file)

        connect_timeout = self._remaining_budget(deadline, cfg["timeout"])
        return ldap3.Server(
            cfg["server"],
            port=cfg["port"],
            use_ssl=cfg["use_ssl"],
            tls=tls_obj,
            connect_timeout=connect_timeout,
            get_info=ldap3.NONE,
        )

    def _read_config(self) -> dict:
        """Read LDAP plugin settings into a dict (contains ``bind_password``; never log)."""
        # get_setting_values_fresh(), not one get_setting_value_fresh() call
        # per key: every LDAP setting, including LDAP_enabled, is
        # toggleable at runtime - AuthManager.get_provider() deliberately
        # never caches the provider object across requests specifically so
        # that takes effect without a restart (its own docstring).
        # use_cache=False alone doesn't actually achieve that - it only
        # skips SETTINGS_SECONDARYCACHE, not the conf.mySettings snapshot
        # underneath it, which is the thing that stays stale (confirmed
        # live to lag minutes under load). Reading every key from one
        # shared snapshot also closes a narrower TOCTOU gap a per-key read
        # would reopen: a settings save landing mid-read could otherwise
        # combine an old value for one key (e.g. LDAP_use_ssl) with a new
        # value for another (e.g. LDAP_use_start_tls) - with both landing
        # False, the connection code below sends the bind over a plaintext
        # socket instead of either the old or the new TLS configuration.
        raw = get_setting_values_fresh([
            "LDAP_enabled", "LDAP_server", "LDAP_port", "LDAP_use_ssl", "LDAP_use_start_tls",
            "LDAP_tls_verify_cert", "LDAP_ca_cert_path", "LDAP_disable_local_admin",
            "LDAP_direct_bind_format", "LDAP_bind_dn", "LDAP_bind_password", "LDAP_base_dn",
            "LDAP_user_filter", "LDAP_username_attribute",
        ])

        def get_setting(key_name: str, default_value, type_cast):
            """Cast *key_name*'s already-fetched value in *raw* to *type_cast*, falling back to *default_value*."""
            db_val = raw.get(key_name)
            if db_val is not None and db_val != "":
                if type_cast is bool:
                    return str(db_val).lower() in ("true", "1", "yes") if isinstance(db_val, str) else bool(db_val)
                try:
                    return type_cast(db_val)
                except ValueError:
                    mylog("minimal", [f"[auth.ldap] Invalid {type_cast.__name__} in database setting {key_name}: {db_val}"])
                    return default_value

            return default_value

        # IMPORTANT: never pass the returned dict to a log function — it contains bind_password.
        cfg = {
            "enabled": get_setting("LDAP_enabled", False, bool),
            "server": get_setting("LDAP_server", "", str).strip(),
            "port": get_setting("LDAP_port", 389, int),
            "use_ssl": get_setting("LDAP_use_ssl", False, bool),
            "use_start_tls": get_setting("LDAP_use_start_tls", False, bool),
            "tls_verify_cert": get_setting("LDAP_tls_verify_cert", True, bool),
            "ca_cert_path": get_setting("LDAP_ca_cert_path", "", str).strip(),
            "disable_local_admin": get_setting("LDAP_disable_local_admin", False, bool),
            "direct_bind_format": get_setting("LDAP_direct_bind_format", "", str).strip(),
            "bind_dn": get_setting("LDAP_bind_dn", "", str).strip(),
            "bind_password": get_setting("LDAP_bind_password", "", str).strip(),
            "base_dn": get_setting("LDAP_base_dn", "", str).strip(),
            "user_filter": get_setting("LDAP_user_filter", "(uid={username})", str).strip(),
            "username_attr": get_setting("LDAP_username_attribute", "uid", str).strip(),
            "timeout": 5,
            "total_timeout": 10,
        }

        server = cfg["server"]
        # Validate that the server value matches an RFC 1123 hostname/FQDN,
        # an IPv4 address (e.g. 192.168.1.10), or bracketed IPv6 address (e.g. [::1])
        if server and not re.match(
            r'^(?:[a-zA-Z0-9](?:[a-zA-Z0-9\-]{0,61}[a-zA-Z0-9])?(?:\.[a-zA-Z0-9](?:[a-zA-Z0-9\-]{0,61}[a-zA-Z0-9])?)*'
            r'|\d{1,3}(?:\.\d{1,3}){3}'
            r'|\[[\da-fA-F:]+\])$',
            server
        ):
            mylog("minimal", [f"[auth.ldap] LDAP_server value '{sanitize_for_log(server)}' does not look like a valid hostname or IP"])

        return cfg

    def _create_secure_connection(
        self, ldap3, server_obj, cfg: dict, user: Optional[str], password: Optional[str],
        authentication, deadline: Optional[float] = None,
    ):
        """
        Creates a secure LDAP connection, handling the StartTLS sequence
        correctly before binding while honoring *deadline*.
        """
        op_timeout = self._remaining_budget(deadline, cfg["timeout"])
        conn = ldap3.Connection(
            server_obj,
            user=user,
            password=password,
            auto_bind=ldap3.AUTO_BIND_NONE,
            authentication=authentication,
            receive_timeout=op_timeout,
        )

        try:
            if cfg["use_start_tls"] and not cfg["use_ssl"]:
                self._apply_socket_timeout(conn, self._remaining_budget(deadline, cfg["timeout"]))
                if not conn.start_tls():
                    mylog("minimal", [f"[auth.ldap] StartTLS negotiation failed: {conn.result}"])
                    conn.unbind()
                    return conn, False

            self._apply_socket_timeout(conn, self._remaining_budget(deadline, cfg["timeout"]))
            if not conn.bind():
                return conn, False
        except BaseException:
            conn.unbind()
            raise

        return conn, True

    def _resolve_user_dn(
        self, ldap3, server_obj, cfg: dict, username: str, deadline: Optional[float] = None,
    ) -> Optional[str]:
        """
        Bind with the service account and search for the user's DN.
        Returns the DN string on success, None if user is not found.
        Raises if the connection itself fails or *deadline* is exceeded.
        """
        safe_username = _escape_ldap_filter(username)
        search_filter = cfg["user_filter"].replace("{username}", safe_username)

        authentication = ldap3.SIMPLE if cfg["bind_dn"] else ldap3.ANONYMOUS
        conn, bind_success = self._create_secure_connection(
            ldap3, server_obj, cfg,
            user=cfg["bind_dn"] or None,
            password=cfg["bind_password"] or None,
            authentication=authentication,
            deadline=deadline,
        )

        try:
            if not bind_success:
                mylog("none", [f"[auth.ldap] Service-account bind failed: {conn.result}"])
                raise ConnectionError(f"LDAP service-account bind failed: {conn.result}")

            search_timeout = self._remaining_budget(deadline, cfg["timeout"])
            self._apply_socket_timeout(conn, search_timeout)
            search_success = conn.search(
                search_base=cfg["base_dn"],
                search_filter=search_filter,
                search_scope=ldap3.SUBTREE,
                attributes=[cfg["username_attr"]],
                size_limit=2,
                time_limit=search_timeout,
            )

            if not search_success:
                mylog("minimal", [f"[auth.ldap] Search operation failed for user '{sanitize_for_log(username)}': {conn.result}"])
                raise RuntimeError(f"LDAP search operation failed: {conn.result}")

            entries = conn.entries
            if not entries or len(entries) != 1:
                mylog("verbose", [
                    f"[auth.ldap] User '{sanitize_for_log(username)}' not found "
                    f"(got {len(entries)} entries for filter {sanitize_for_log(search_filter)})"
                ])
                return None

            return entries[0].entry_dn

        finally:
            conn.unbind()

    def _bind_as_user(
        self, ldap3, server_obj, cfg: dict,
        user_dn: str, username: str, password: str,
        deadline: Optional[float] = None,
    ) -> AuthResult:
        """
        Attempt to bind as *user_dn* using the supplied *password*.
        A successful bind confirms valid credentials.
        """
        conn, bind_success = self._create_secure_connection(
            ldap3, server_obj, cfg,
            user=user_dn,
            password=password,
            authentication=ldap3.SIMPLE,
            deadline=deadline,
        )

        try:
            if bind_success:
                return AuthResult.ok(username, self.name)

            mylog("verbose", [f"[auth.ldap] User bind failed for DN '{sanitize_for_log(user_dn)}': {conn.result}"])
            return AuthResult.fail(self.name)

        finally:
            conn.unbind()
