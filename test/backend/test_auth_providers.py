"""
Unit tests for the NetAlertX auth provider stack.

These tests use unittest.mock.patch so they can run without a live database,
LDAP server, or running Flask application.
"""

from __future__ import annotations

import hashlib
import sys
import os
import threading
import time
from unittest.mock import patch, MagicMock

import pytest

@pytest.fixture(autouse=True)
def mock_all_mylogs():
    with patch("auth.local_provider.mylog"), \
         patch("auth.ldap_provider.mylog"), \
         patch("auth.manager.mylog"), \
         patch("helper.mylog"), \
         patch("logger.mylog"):
        yield

# Register NetAlertX server directory so bare module imports resolve
INSTALL_PATH = os.getenv("NETALERTX_APP", "/app")
sys.path.extend([f"{INSTALL_PATH}/front/plugins", f"{INSTALL_PATH}/server"])

from auth.base import AuthResult  # noqa: E402
from auth.ldap_provider import LdapProvider, _escape_dn_value, _escape_ldap_filter  # noqa: E402
from auth.local_provider import LocalProvider  # noqa: E402
from auth.manager import AuthManager  # noqa: E402


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _sha256(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


# ===========================================================================
# AuthResult
# ===========================================================================

class TestAuthResult:
    def test_ok_factory(self):
        from auth.base import AuthResult
        r = AuthResult.ok("alice", "local")
        assert r.success is True
        assert r.username == "alice"
        assert r.provider == "local"
        assert r.error == ""

    def test_fail_factory(self):
        from auth.base import AuthResult
        r = AuthResult.fail("ldap", "bad creds")
        assert r.success is False
        assert r.provider == "ldap"
        assert r.error == "bad creds"


# ===========================================================================
# LocalProvider
# ===========================================================================

class TestLocalProvider:
    def test_correct_password(self):
        from auth.local_provider import LocalProvider
        pw = "correct_horse"
        with patch("auth.local_provider.get_setting_value_fresh", return_value=_sha256(pw)):
            result = LocalProvider().authenticate("admin", pw)
        assert result.success is True
        assert result.provider == "local"
        assert result.username == "admin"

    def test_wrong_password(self):
        from auth.local_provider import LocalProvider
        pw = "correct_horse"
        with patch("auth.local_provider.get_setting_value_fresh", return_value=_sha256(pw)):
            result = LocalProvider().authenticate("admin", "wrong_password")
        assert result.success is False
        assert result.provider == "local"

    def test_empty_password_rejected(self):
        from auth.local_provider import LocalProvider
        with patch("auth.local_provider.get_setting_value_fresh", return_value=_sha256("abc")):
            result = LocalProvider().authenticate("admin", "")
        assert result.success is False

    def test_missing_stored_hash(self):
        from auth.local_provider import LocalProvider
        with patch("auth.local_provider.get_setting_value_fresh", return_value=""), \
             patch("auth.local_provider.mylog"):
            result = LocalProvider().authenticate("admin", "anything")
        assert result.success is False

    def test_default_password_hash(self):
        """The shipped default password '123456' must authenticate correctly."""
        from auth.local_provider import LocalProvider
        default_hash = "8d969eef6ecad3c29a3a629280e686cf0c3f5d5a86aff3ca12020c923adc6c92"
        with patch("auth.local_provider.get_setting_value_fresh", return_value=default_hash):
            result = LocalProvider().authenticate("admin", "123456")
        assert result.success is True

    def test_any_username_accepted(self):
        """Local provider does not validate username — any value should work."""
        from auth.local_provider import LocalProvider
        pw = "secret"
        with patch("auth.local_provider.get_setting_value_fresh", return_value=_sha256(pw)):
            result = LocalProvider().authenticate("anyone", pw)
        assert result.success is True
        assert result.username == "anyone"

    def test_reads_setpwd_password_via_get_setting_value_fresh(self):
        """SETPWD_password must reflect a just-saved app.conf change on the
        very next request - get_setting_value(..., use_cache=False) alone
        doesn't achieve that (it still reads the possibly-stale
        conf.mySettings snapshot underneath; confirmed live this exact gap
        let a wrong password through right after a CI test enabled
        protection). get_setting_value_fresh() is the real mechanism now."""
        calls = []

        def fake_get_setting_value_fresh(key, default="", use_cache=True):
            """Record every call, always returning the correct_horse hash."""
            calls.append(key)
            return _sha256("correct_horse")

        with patch("auth.local_provider.get_setting_value_fresh", fake_get_setting_value_fresh):
            LocalProvider().authenticate("admin", "correct_horse")
        assert calls == ["SETPWD_password"]


# ===========================================================================
# LdapProvider
# ===========================================================================

class TestLdapProvider:
    """LdapProvider is tested with a fully mocked ldap3 module."""

    def _cfg(self, **overrides):
        cfg = {
            "server": "ldap.example.com",
            "port": 389,
            "use_ssl": False,
            "use_start_tls": False,
            "bind_dn": "cn=svc,dc=example,dc=com",
            "bind_password": "svc_pass",
            "base_dn": "dc=example,dc=com",
            "user_filter": "(uid={username})",
            "username_attr": "uid",
            "timeout": 5,
        }
        cfg.update(overrides)
        return cfg

    def _make_ldap3_mock(self, *, bind_success=True, search_entries=1, user_bind_success=True):
        """Build a mock ldap3 module with the minimal interface needed."""
        ldap3 = MagicMock()
        ldap3.NONE = "NONE"
        ldap3.SIMPLE = "SIMPLE"
        ldap3.ANONYMOUS = "ANONYMOUS"
        ldap3.AUTO_BIND_NONE = "AUTO_BIND_NONE"
        ldap3.SUBTREE = "SUBTREE"

        # Service account connection
        svc_conn = MagicMock()
        svc_conn.bind.return_value = bind_success
        svc_conn.result = {"description": "success"} if bind_success else {"description": "invalidCredentials"}
        fake_entries = [MagicMock(entry_dn="uid=alice,dc=example,dc=com") for _ in range(search_entries)]
        svc_conn.entries = fake_entries

        # User connection
        user_conn = MagicMock()
        user_conn.bind.return_value = user_bind_success
        user_conn.result = {"description": "success"} if user_bind_success else {"description": "invalidCredentials"}

        # Connection() always returns svc_conn first, then user_conn
        ldap3.Connection.side_effect = [svc_conn, user_conn]
        ldap3.Server.return_value = MagicMock()

        return ldap3, svc_conn, user_conn

    def test_successful_authentication(self):
        from auth.ldap_provider import LdapProvider
        provider = LdapProvider()
        ldap3_mock, _, _ = self._make_ldap3_mock()

        with patch("auth.ldap_provider.ldap3", ldap3_mock), \
             patch("auth.ldap_provider.get_setting_values_fresh",
                   side_effect=lambda keys, defaults=None, use_cache=True: {
                       k: self._cfg().get(k.replace("LDAP_", ""), "") for k in keys
                   }):
            provider._read_config = lambda: self._cfg()
            result = provider.authenticate("alice", "password")

        assert result.success is True
        assert result.provider == "ldap"
        assert result.username == "alice"

    def test_service_account_bind_fails(self):
        from auth.ldap_provider import LdapProvider
        provider = LdapProvider()
        ldap3_mock, _, _ = self._make_ldap3_mock(bind_success=False)

        with patch.dict("sys.modules", {"ldap3": ldap3_mock}):
            provider._read_config = lambda: self._cfg()
            with pytest.raises(ConnectionError):
                provider._resolve_user_dn(ldap3_mock, MagicMock(), self._cfg(), "alice")

    def test_user_not_found_in_ldap(self):
        from auth.ldap_provider import LdapProvider
        provider = LdapProvider()
        ldap3_mock, _, _ = self._make_ldap3_mock(search_entries=0)

        with patch.dict("sys.modules", {"ldap3": ldap3_mock}):
            provider._read_config = lambda: self._cfg()
            result = provider._resolve_user_dn(ldap3_mock, MagicMock(), self._cfg(), "unknown_user")
        assert result is None

    def test_search_failure_raises_infrastructure_error(self):
        """A failed conn.search() (e.g. bad base_dn, filter error, permissions) must raise RuntimeError and trigger infrastructure-error handling rather than USER_NOT_FOUND."""
        provider = LdapProvider()
        ldap3_mock, svc_conn, _ = self._make_ldap3_mock(search_entries=1)
        svc_conn.search.return_value = False
        svc_conn.result = {"result": 32, "description": "noSuchObject"}

        cfg = self._cfg(enabled=True, disable_local_admin=False)
        with patch("auth.ldap_provider.ldap3", ldap3_mock):
            provider._read_config = lambda: cfg
            with pytest.raises(RuntimeError, match="LDAP search operation failed"):
                provider.authenticate("alice", "password")

        # AuthManager must treat a failed search as an infrastructure error (fail-closed for non-admin, fallback for admin)
        ldap3_mock2, svc_conn2, _ = self._make_ldap3_mock(search_entries=1)
        svc_conn2.search.return_value = False
        svc_conn2.result = {"result": 32, "description": "noSuchObject"}
        manager = AuthManager()
        with patch("auth.ldap_provider.ldap3", ldap3_mock2), \
             patch("auth.manager.LdapProvider._read_config", return_value=cfg), \
             patch("auth.manager.get_setting_value_fresh", return_value=True), \
             patch("auth.manager.LocalProvider.authenticate") as mock_local:
            non_admin_res = manager.authenticate("alice", "password")

        assert non_admin_res.success is False
        assert non_admin_res.error == "LDAP infrastructure error"
        mock_local.assert_not_called()

    def test_real_code_bug_in_ldap_authenticate_is_not_mislabeled_as_infrastructure_error(self):
        """AuthManager's except clause around provider.authenticate() must catch
        only LDAP's own genuine infrastructure/timeout exceptions, not a bare
        Exception - otherwise an unrelated code bug (e.g. an AttributeError
        from a future refactor) gets silently relabeled 'LDAP infrastructure
        error' and can trigger the admin local-fallback path, instead of
        surfacing as the real, visible bug it is."""
        cfg = self._cfg(enabled=True, disable_local_admin=False)
        manager = AuthManager()
        with patch("auth.manager.LdapProvider._read_config", return_value=cfg), \
             patch("auth.manager.get_setting_value_fresh", return_value=True), \
             patch("auth.manager.LdapProvider.authenticate", side_effect=AttributeError("boom")), \
             patch("auth.manager.LocalProvider.authenticate") as mock_local:
            with pytest.raises(AttributeError, match="boom"):
                manager.authenticate("admin", "password")
        mock_local.assert_not_called()

    def test_malformed_ldap_hostname_falls_back_to_local_admin(self):
        """A malformed LDAP_server value (an operator typo - a stray double
        dot, an overly long label) is a genuine LDAP-infrastructure problem,
        not a code bug, but it fails differently from the deliberate
        ConnectionError/RuntimeError/TimeoutError raise sites in
        ldap_provider.py: confirmed live that ldap3's own socket resolution
        raises a bare UnicodeEncodeError (a UnicodeError subclass) for
        several realistic malformed-hostname shapes, never wrapped in
        LDAPException. Before UnicodeError was added to
        _LDAP_INFRASTRUCTURE_ERRORS, this would propagate uncaught instead
        of falling back to the local admin account, unlike every other
        genuine LDAP outage."""
        cfg = self._cfg(enabled=True, disable_local_admin=False)
        manager = AuthManager()
        with patch("auth.manager.LdapProvider._read_config", return_value=cfg), \
             patch("auth.manager.get_setting_value_fresh", return_value=True), \
             patch("auth.manager.LdapProvider.authenticate", side_effect=UnicodeEncodeError("idna", "", 0, 1, "label empty")), \
             patch("auth.manager.LocalProvider.authenticate", return_value=AuthResult.ok("admin", "local")) as mock_local:
            result = manager.authenticate("admin", "password")
        assert result.success is True
        assert result.provider == "local"
        mock_local.assert_called_once_with("admin", "password")

    def test_user_password_wrong(self):
        from auth.ldap_provider import LdapProvider
        provider = LdapProvider()

        ldap3 = MagicMock()
        ldap3.SIMPLE = "SIMPLE"
        ldap3.AUTO_BIND_NONE = "AUTO_BIND_NONE"

        user_conn = MagicMock()
        user_conn.bind.return_value = False
        user_conn.result = {"description": "invalidCredentials"}
        ldap3.Connection.return_value = user_conn

        with patch.dict("sys.modules", {"ldap3": ldap3}):
            provider._read_config = lambda: self._cfg()
            result = provider._bind_as_user(
                ldap3, MagicMock(), self._cfg(),
                "uid=alice,dc=example,dc=com", "alice", "wrong"
            )
        assert result.success is False

    def test_reads_config_via_get_setting_values_fresh(self):
        """LDAP_enabled and the rest of the LDAP config are toggleable at
        runtime - AuthManager.get_provider() deliberately never caches the
        provider object across requests specifically so this takes effect
        without a restart (its own docstring), but that promise is empty
        if the underlying setting read is itself stale.
        get_setting_value(..., use_cache=False) didn't actually achieve
        that (it still read the possibly-stale conf.mySettings snapshot
        underneath); get_setting_values_fresh() is the real mechanism now -
        reading every LDAP setting from one shared snapshot in a single
        call, rather than one get_setting_value_fresh() call per key,
        closes the narrower TOCTOU gap a per-key read would reopen (a
        settings save landing mid-read combining an old value for one key
        with a new value for another)."""
        calls = []

        def fake_get_setting_values_fresh(keys, defaults=None, use_cache=True):
            """Record every key requested in one batch call."""
            calls.append(list(keys))
            return {k: "" for k in keys}

        with patch("auth.ldap_provider.get_setting_values_fresh", fake_get_setting_values_fresh):
            LdapProvider()._read_config()

        assert len(calls) == 1, "expected _read_config() to read every LDAP setting in a single batch call"
        assert "LDAP_enabled" in calls[0]

    def test_missing_server_config(self):
        from auth.ldap_provider import LdapProvider
        provider = LdapProvider()
        with patch("auth.ldap_provider.get_setting_values_fresh", return_value={}):
            result = provider.authenticate("alice", "pw")
        assert result.success is False

    def test_ldap_filter_escaping(self):
        """Special characters in username must be escaped in the LDAP filter."""
        from auth.ldap_provider import _escape_ldap_filter
        assert _escape_ldap_filter("a*b(c)d\\e\x00f") == r"a\2ab\28c\29d\5ce\00f"

    def test_escape_dn_value_plain_and_empty(self):
        """Plain usernames and empty strings pass through _escape_dn_value unchanged."""
        from auth.ldap_provider import _escape_dn_value
        assert _escape_dn_value("alice") == "alice"
        assert _escape_dn_value("alice.smith_01") == "alice.smith_01"
        assert _escape_dn_value("") == ""

    def test_escape_dn_value_rfc4514_special_chars(self):
        """All RFC 4514 special characters and DN injection payloads must be escaped."""
        from auth.ldap_provider import _escape_dn_value
        assert _escape_dn_value('a,b+c"d\\e<f>g;h#i=j') == r'a\,b\+c\"d\\e\<f\>g\;h\#i\=j'
        assert _escape_dn_value("alice,ou=admins,dc=evil") == r"alice\,ou\=admins\,dc\=evil"

    def test_escape_dn_value_leading_trailing_spaces_and_hash(self):
        """Leading/trailing spaces and leading '#' must be escaped per RFC 4514 Section 2.4."""
        from auth.ldap_provider import _escape_dn_value
        assert _escape_dn_value(" alice") == r"\ alice"
        assert _escape_dn_value("alice ") == r"alice\ "
        assert _escape_dn_value(" alice ") == r"\ alice\ "
        assert _escape_dn_value(" ") == r"\ "
        assert _escape_dn_value("#admin") == r"\#admin"

    def test_direct_bind_format_uses_escaped_dn_value(self):
        """direct_bind_format must escape username via _escape_dn_value before binding."""
        from auth.ldap_provider import LdapProvider
        provider = LdapProvider()
        ldap3_mock = MagicMock()
        ldap3_mock.NONE = "NONE"
        ldap3_mock.SIMPLE = "SIMPLE"
        ldap3_mock.AUTO_BIND_NONE = "AUTO_BIND_NONE"
        user_conn = MagicMock()
        user_conn.bind.return_value = True
        user_conn.result = {"description": "success"}
        ldap3_mock.Connection.return_value = user_conn
        ldap3_mock.Server.return_value = MagicMock()

        cfg = self._cfg(direct_bind_format="uid={username},ou=users,dc=example,dc=com")
        with patch("auth.ldap_provider.ldap3", ldap3_mock):
            provider._read_config = lambda: cfg
            result = provider.authenticate("alice,ou=admins", "secret")

        assert result.success is True
        _, kwargs = ldap3_mock.Connection.call_args
        assert kwargs["user"] == r"uid=alice\,ou\=admins,ou=users,dc=example,dc=com"

    def test_missing_ldap3_package(self):
        """Graceful failure when ldap3 is not installed."""
        from auth.ldap_provider import LdapProvider
        provider = LdapProvider()
        provider._read_config = lambda: self._cfg()

        with patch("auth.ldap_provider.ldap3", None):
            result = provider.authenticate("alice", "pw")
        assert result.success is False

    def test_cumulative_deadline_across_multiple_ldap_operations(self):
        """Delays across multiple LDAP operations exceeding total_timeout raise TimeoutError and allow admin fallback."""
        # Simulate monotonic clock advancing across StartTLS (4s), service bind (4s), and search (4s)
        # Each individual op is < 5s receive_timeout, but cumulative 12s exceeds total_timeout=10s.
        clock = {"t": 100.0}

        def fake_monotonic():
            return clock["t"]

        ldap3_mock, svc_conn, _ = self._make_ldap3_mock()
        svc_conn.start_tls.side_effect = lambda: (clock.__setitem__("t", clock["t"] + 4.0) or True)
        svc_conn.bind.side_effect = lambda: (clock.__setitem__("t", clock["t"] + 4.0) or True)
        svc_conn.search.side_effect = lambda **kw: (clock.__setitem__("t", clock["t"] + 4.0) or True)

        cfg = self._cfg(enabled=True, use_start_tls=True, tls_verify_cert=False, ca_cert_path="", timeout=5, total_timeout=10, disable_local_admin=False)

        provider = LdapProvider()
        with patch("auth.ldap_provider.ldap3", ldap3_mock), \
             patch("auth.ldap_provider.time.monotonic", side_effect=fake_monotonic):
            provider._read_config = lambda: cfg
            with pytest.raises(TimeoutError, match="deadline exceeded"):
                provider.authenticate("admin", "secret")

        # Verify AuthManager catches the TimeoutError and falls back to local admin
        clock["t"] = 200.0
        ldap3_mock2, svc_conn2, _ = self._make_ldap3_mock()
        svc_conn2.start_tls.side_effect = lambda: (clock.__setitem__("t", clock["t"] + 4.0) or True)
        svc_conn2.bind.side_effect = lambda: (clock.__setitem__("t", clock["t"] + 4.0) or True)
        svc_conn2.search.side_effect = lambda **kw: (clock.__setitem__("t", clock["t"] + 4.0) or True)

        manager = AuthManager()
        with patch("auth.ldap_provider.ldap3", ldap3_mock2), \
             patch("auth.ldap_provider.time.monotonic", side_effect=fake_monotonic), \
             patch("auth.manager.LdapProvider._read_config", return_value=cfg), \
             patch("auth.manager.get_setting_value_fresh", return_value=True), \
             patch("auth.manager.LocalProvider.authenticate", return_value=AuthResult.ok("admin", "local")) as mock_local:
            result = manager.authenticate("admin", "secret")

        mock_local.assert_called_once_with("admin", "secret")
        assert result.success is True
        assert result.provider == "local"

    def test_stalled_ldap_operation_aborts_at_wall_clock_deadline(self):
        """An in-progress stalled LDAP operation (e.g. hung DNS or silent socket) must abort at total_timeout."""
        unblock = threading.Event()
        ldap3_mock, svc_conn, _ = self._make_ldap3_mock()

        def stalled_bind():
            unblock.wait(timeout=5.0)
            return True

        svc_conn.bind.side_effect = stalled_bind
        cfg = self._cfg(enabled=True, timeout=5, total_timeout=1.1, disable_local_admin=False)

        try:
            provider = LdapProvider()
            start = time.monotonic()
            with patch("auth.ldap_provider.ldap3", ldap3_mock):
                provider._read_config = lambda: cfg
                with pytest.raises(TimeoutError, match="deadline exceeded"):
                    provider.authenticate("admin", "secret")
            elapsed = time.monotonic() - start
            assert elapsed < 2.0, f"Expected abort near 1.1s deadline, took {elapsed:.2f}s"

            # Verify AuthManager falls back to local admin promptly on stalled LDAP
            ldap3_mock2, svc_conn2, _ = self._make_ldap3_mock()
            svc_conn2.bind.side_effect = stalled_bind
            manager = AuthManager()
            start = time.monotonic()
            with patch("auth.ldap_provider.ldap3", ldap3_mock2), \
                 patch("auth.manager.LdapProvider._read_config", return_value=cfg), \
                 patch("auth.manager.get_setting_value_fresh", return_value=True), \
                 patch("auth.manager.LocalProvider.authenticate", return_value=AuthResult.ok("admin", "local")) as mock_local:
                result = manager.authenticate("admin", "secret")
            elapsed = time.monotonic() - start

            mock_local.assert_called_once_with("admin", "secret")
            assert result.success is True
            assert result.provider == "local"
            assert elapsed < 2.0, f"Expected fallback near 1.1s deadline, took {elapsed:.2f}s"
        finally:
            unblock.set()

    def test_repeated_stalls_hit_worker_capacity_and_release_on_exit(self):
        """Repeated stalled LDAP calls fail fast once worker capacity is exhausted and recover after workers exit."""
        unblock = threading.Event()
        started = threading.Event()

        def stalled_auth(*args, **kwargs):
            started.set()
            unblock.wait(timeout=5.0)
            return AuthResult.ok("admin", "ldap")

        cfg = self._cfg(enabled=True, timeout=5, total_timeout=0.05, disable_local_admin=False)
        small_sem = threading.BoundedSemaphore(1)
        ldap3_mock = MagicMock()

        try:
            with patch("auth.ldap_provider._ldap_worker_semaphore", small_sem), \
                 patch("auth.ldap_provider.ldap3", ldap3_mock), \
                 patch.object(LdapProvider, "_authenticate_with_ldap", side_effect=stalled_auth):
                # First call occupies the single worker slot and times out at total_timeout
                provider = LdapProvider()
                provider._read_config = lambda: cfg
                with pytest.raises(TimeoutError, match="deadline exceeded"):
                    provider.authenticate("admin", "secret")
                assert started.wait(timeout=1.0), "Worker thread did not start"

                # Second call while first worker is still stalled must fail fast with capacity exhausted
                start = time.monotonic()
                with pytest.raises(TimeoutError, match="capacity exhausted"):
                    provider.authenticate("admin", "secret")
                assert (time.monotonic() - start) < 0.2

                # AuthManager must fall back to local admin immediately on capacity exhaustion
                manager = AuthManager()
                start = time.monotonic()
                with patch("auth.manager.LdapProvider._read_config", return_value=cfg), \
                     patch("auth.manager.get_setting_value_fresh", return_value=True), \
                     patch("auth.manager.LocalProvider.authenticate", return_value=AuthResult.ok("admin", "local")) as mock_local:
                    result = manager.authenticate("admin", "secret")
                assert result.success is True
                assert result.provider == "local"
                mock_local.assert_called_once_with("admin", "secret")
                assert (time.monotonic() - start) < 0.2

                # Unblock the stalled worker and verify the slot is released on worker exit
                unblock.set()
                acquired = small_sem.acquire(timeout=2.0)
                assert acquired is True, "Worker slot must be released when stalled worker exits"
                small_sem.release()
        finally:
            unblock.set()


# ===========================================================================
# AuthManager
# ===========================================================================

class TestAuthManager:
    def test_uses_local_when_ldap_disabled(self):
        from auth.manager import AuthManager
        with patch("auth.manager.get_setting_value_fresh", return_value=False):
            manager = AuthManager()
            provider = manager.get_provider()
        assert provider.name == "local"

    def test_uses_ldap_when_ldap_enabled(self):
        from auth.manager import AuthManager
        with patch("auth.manager.LdapProvider._read_config", return_value={"enabled": True}):
            manager = AuthManager()
            provider = manager.get_provider()
        assert provider.name == "ldap"

    def test_authenticate_uses_local_when_ldap_disabled(self):
        from auth.manager import AuthManager
        from auth.base import AuthResult
        
        manager = AuthManager()
        with patch("auth.manager.get_setting_value_fresh", return_value=False), \
             patch("auth.manager.LocalProvider.authenticate", return_value=AuthResult.ok("admin", "local")) as mock_auth:
            result = manager.authenticate("admin", "pass")
            
        mock_auth.assert_called_once_with("admin", "pass")
        assert result.success is True

    def test_authenticate_uses_ldap_when_ldap_enabled(self):
        from auth.manager import AuthManager
        from auth.base import AuthResult

        def mock_settings(key, use_cache=True):
            """Return True for SETPWD_enable_password, False for everything else."""
            if key == "SETPWD_enable_password":
                return True
            return False

        manager = AuthManager()
        with patch("auth.manager.LdapProvider._read_config", return_value={"enabled": True, "disable_local_admin": True}), \
             patch("auth.manager.get_setting_value_fresh", side_effect=mock_settings), \
             patch("auth.manager.LdapProvider.authenticate", return_value=AuthResult.ok("admin", "ldap")) as mock_auth:
            result = manager.authenticate("admin", "pass")
            
        mock_auth.assert_called_once_with("admin", "pass")
        assert result.success is True

    def test_authenticate_fallback_to_local(self):
        from auth.manager import AuthManager
        from auth.base import AuthResult
        from auth.ldap_provider import LdapProvider

        def mock_settings(key, use_cache=True):
            """Return True for LDAP_enabled/SETPWD_enable_password/LDAP_disable_local_admin, False otherwise."""
            if key == "LDAP_enabled":
                return True
            if key == "SETPWD_enable_password":
                return True
            if key == "LDAP_disable_local_admin":
                return True
            return False

        manager = AuthManager()
        with patch("auth.manager.LdapProvider._read_config", return_value={"enabled": True, "disable_local_admin": False}), \
             patch("auth.manager.get_setting_value_fresh", side_effect=mock_settings), \
             patch("auth.manager.LdapProvider.authenticate", return_value=AuthResult.fail("ldap", LdapProvider.USER_NOT_FOUND)), \
             patch("auth.manager.LocalProvider.authenticate", return_value=AuthResult.ok("admin", "local")) as mock_local_auth:
            result = manager.authenticate("admin", "pass")
            
        mock_local_auth.assert_called_once_with("admin", "pass")
        assert result.success is True
        assert result.provider == "local"

    def test_reads_setpwd_enable_password_via_get_setting_value_fresh(self):
        """This module's own docstring already promises toggling LDAP_enabled
        takes effect without a restart - the same freshness guarantee must
        hold for this related setting's read, not just the provider choice.
        use_cache=False alone isn't sufficient for that (see
        get_setting_value_fresh()'s own docstring), so this must go through
        get_setting_value_fresh(), not a plain get_setting_value() call."""
        calls = []

        def mock_settings(key, **kwargs):
            """Record every key read; SETPWD_enable_password reads True, everything else False."""
            calls.append(key)
            if key == "SETPWD_enable_password":
                return True
            return False

        manager = AuthManager()
        with patch("auth.manager.LdapProvider._read_config", return_value={"enabled": True, "disable_local_admin": True}), \
             patch("auth.manager.get_setting_value_fresh", side_effect=mock_settings), \
             patch("auth.manager.LdapProvider.authenticate", return_value=AuthResult.ok("admin", "ldap")):
            manager.authenticate("admin", "pass")

        assert "SETPWD_enable_password" in calls

    def test_authenticate_delegates_provider_selection_to_get_provider(self):
        """authenticate() must use get_provider() as the single source of truth (DRY)."""
        from auth.manager import AuthManager
        from auth.base import AuthResult
        from auth.local_provider import LocalProvider

        manager = AuthManager()
        mock_provider = MagicMock(spec=LocalProvider)
        mock_provider.authenticate.return_value = AuthResult.ok("admin", "local")

        with patch.object(manager, "get_provider", return_value=mock_provider) as mock_get_provider:
            result = manager.authenticate("admin", "pass")

        mock_get_provider.assert_called_once()
        mock_provider.authenticate.assert_called_once_with("admin", "pass")
        assert result.success is True
        assert result.provider == "local"

