"""
AuthManager — selects and dispatches to the correct authentication provider.

Decision logic
--------------
1. If ``LDAP_enabled`` setting is ``True`` → use :class:`LdapProvider`.
2. Otherwise → use :class:`LocalProvider`.

The manager does NOT cache the provider across requests so that toggling
``LDAP_enabled`` at runtime takes effect without a server restart.
"""

from __future__ import annotations

from helper import get_setting_value_fresh
from logger import mylog, sanitize_for_log
from auth.base import AuthProvider, AuthResult
from auth.local_provider import LocalProvider
from auth.ldap_provider import LdapProvider

from ldap3.core.exceptions import LDAPException

# The specific, genuine LDAP infrastructure/timeout failures authenticate()
# can raise (see ldap_provider.py's own raise sites and its worker-thread
# re-raise) - deliberately not a bare Exception, so a real code bug (e.g. an
# AttributeError from a future refactor) propagates as itself instead of
# being silently relabeled "LDAP infrastructure error". UnicodeError (e.g.
# UnicodeEncodeError) is included because ldap3's own socket resolution
# raises it bare, never wrapped in LDAPException, for a malformed
# LDAP_server value (a stray double dot, an overly long label) - a genuine
# operator misconfiguration, not a code bug, confirmed live against the
# real ldap3 resolution path.
_LDAP_INFRASTRUCTURE_ERRORS = (TimeoutError, ConnectionError, RuntimeError, UnicodeError, LDAPException)


class AuthManager:
    """Thin dispatcher that picks the active :class:`AuthProvider`."""

    def get_provider(self) -> AuthProvider:
        """Return the :class:`AuthProvider` appropriate for the current config."""
        ldap_provider = LdapProvider()
        if ldap_provider._read_config().get("enabled", False):
            return ldap_provider
        return LocalProvider()

    def authenticate(self, username: str, password: str) -> AuthResult:
        """Authenticate *username* / *password* with the active provider."""
        provider = self.get_provider()

        if isinstance(provider, LdapProvider):
            ldap_cfg = provider._read_config()
            # get_setting_value_fresh(), not get_setting_value(..., use_cache=False):
            # use_cache=False alone doesn't bypass the conf.mySettings snapshot
            # underneath, which can lag a just-saved app.conf change by minutes
            # under load (see get_setting_value_fresh()'s own docstring) - the
            # same freshness guarantee this module's own docstring already
            # claims for LDAP_enabled applies to this related setting too.
            setpwd_enabled = get_setting_value_fresh("SETPWD_enable_password")
            disable_local = ldap_cfg.get("disable_local_admin", False)

            if not setpwd_enabled and not disable_local:
                mylog(
                    "minimal",
                    [
                        "[auth.manager] LDAP is enabled but "
                        "SETPWD_enable_password is disabled. Local admin account is still active unless explicitly disabled in LDAP settings "
                        "(not recommended)."
                    ],
                )

            mylog("verbose", ["[auth.manager] Trying LDAP provider"])
            try:
                ldap_result = provider.authenticate(username, password)
                if ldap_result.success:
                    return ldap_result

                # If the user doesn't exist in LDAP, we can fallback to local auth
                if ldap_result.error == LdapProvider.USER_NOT_FOUND:
                    if not disable_local:
                        # Only the built-in local admin is a recovery account;
                        # all other identities must exist in LDAP.
                        if username != "admin":
                            mylog("verbose", [f"[auth.manager] Local fallback denied for non-admin user '{sanitize_for_log(username)}'"])
                            return ldap_result
                        mylog("minimal", ["[auth.manager] User not found in LDAP, falling back to local provider"])
                        local_result = LocalProvider().authenticate(username, password)
                        if not local_result.success:
                            mylog("verbose", [f"[auth.manager] Authentication failed for user '{sanitize_for_log(username)}' via both ldap and local"])
                        return local_result
                    else:
                        mylog("verbose", ["[auth.manager] User not found in LDAP, but local fallback is disabled."])
                        return ldap_result

                # LDAP returned failure without exception, which means invalid credentials
                # We should NOT fallback if the LDAP server explicitly rejected them
                if not disable_local:
                    mylog("minimal", ["[auth.manager] LDAP explicitly rejected credentials, no fallback to local provider"])
                else:
                    mylog("verbose", [f"[auth.manager] Authentication failed for user '{sanitize_for_log(username)}' via ldap"])
                return ldap_result
            except _LDAP_INFRASTRUCTURE_ERRORS as e:
                # Infrastructure error
                mylog("minimal", [f"[auth.manager] LDAP infrastructure error: {e}."])

                if not disable_local and username == "admin":
                    mylog("minimal", ["[auth.manager] LDAP failed, falling back to local provider for 'admin' user"])
                    local_result = LocalProvider().authenticate(username, password)
                    if not local_result.success:
                        mylog("verbose", [f"[auth.manager] Authentication failed for user '{sanitize_for_log(username)}' via both ldap and local"])
                    return local_result

                mylog("minimal", ["[auth.manager] Authentication failed securely (fail-closed)."])
                return AuthResult.fail("ldap", "LDAP infrastructure error")

        mylog("verbose", ["[auth.manager] Using local provider"])
        local_result = provider.authenticate(username, password)
        if not local_result.success:
            mylog("verbose", [f"[auth.manager] Authentication failed for user '{sanitize_for_log(username)}' via local"])
        return local_result
