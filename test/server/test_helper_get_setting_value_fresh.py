"""
Regression test for get_setting_value_fresh() (server/helper.py):

use_cache=False alone does not make get_setting_value() instantly reflect a
just-written app.conf change - it only skips SETTINGS_SECONDARYCACHE, not
the conf.mySettings snapshot underneath it, which is refreshed only by the
main loop's own periodic importConfigs() cycle. Confirmed live that this
snapshot can lag a just-saved app.conf change by minutes under load.
get_setting_value_fresh() reads app.conf directly instead, for settings
where that lag is a real, security-relevant problem (SETPWD_password,
SETPWD_enable_password, LDAP_enabled, LDAP_*, CORS_ORIGINS).

    pytest test/server/test_helper_get_setting_value_fresh.py -v
"""

import os
import sys
from unittest.mock import patch

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "server"))

import helper  # noqa: E402


def test_reads_app_conf_directly_not_the_stale_conf_mysettings_path():
    """Mocking get_setting_value() to the *opposite* answer than the
    direct file read proves this function actually uses the fresh read
    for its real decision, not the cached conf.mySettings-backed path."""
    with patch.object(helper, "read_config_file", return_value={"SETPWD_enable_password": True}), \
         patch.object(helper, "get_setting_value", return_value=False):
        assert helper.get_setting_value_fresh("SETPWD_enable_password") is True


def test_falls_back_to_get_setting_value_on_file_read_failure():
    """A transient failure reading app.conf directly (e.g. saveSettings()
    briefly truncating it mid-rewrite) must fall back to
    get_setting_value(), not raise."""
    with patch.object(helper, "read_config_file", side_effect=OSError("boom")), \
         patch.object(helper, "get_setting_value", return_value="fallback-value") as mock_fallback:
        assert helper.get_setting_value_fresh("SETPWD_password", default="") == "fallback-value"
    mock_fallback.assert_called_once_with("SETPWD_password", "", use_cache=True)


def test_falls_back_to_default_when_key_is_absent_from_app_conf():
    """A key genuinely missing from the direct read (not a read failure)
    must still fall through to get_setting_value() - the direct read
    succeeding with an incomplete dict is a different case from it
    failing outright, and both must still resolve to something sensible
    rather than returning None silently."""
    with patch.object(helper, "read_config_file", return_value={}), \
         patch.object(helper, "get_setting_value", return_value="from-cache") as mock_fallback:
        assert helper.get_setting_value_fresh("SOME_OTHER_KEY", default="x") == "from-cache"
    mock_fallback.assert_called_once_with("SOME_OTHER_KEY", "x", use_cache=True)


def test_use_cache_parameter_is_forwarded_to_the_fallback():
    """use_cache must still reach get_setting_value() on the fallback
    path - this function's own freshness guarantee is orthogonal to that
    flag, not a silent override of it."""
    with patch.object(helper, "read_config_file", side_effect=OSError("boom")), \
         patch.object(helper, "get_setting_value", return_value=True) as mock_fallback:
        helper.get_setting_value_fresh("LDAP_enabled", use_cache=False)
    mock_fallback.assert_called_once_with("LDAP_enabled", "", use_cache=False)


def test_an_app_conf_override_value_wins_over_the_stale_app_conf_literal():
    """importConfigs() applies app_conf_override.json's entries via ccd()
    with forceDefault=True, unconditionally overriding whatever app.conf
    itself contains - confirmed by reading server/initialise.py's own
    APP_CONF_OVERRIDE handling. The direct-file-read fast path must honor
    that same precedence; reading app.conf alone would silently resurrect
    a value an operator deliberately overrode via APP_CONF_OVERRIDE (a
    real, documented deployment mechanism - see server/plugins/auth_ldap's
    own README example enabling LDAP_enabled this way with no matching
    app.conf line at all)."""
    with patch.object(helper, "_read_app_conf_override", return_value={"LDAP_enabled": True}), \
         patch.object(helper, "read_config_file", return_value={"LDAP_enabled": False}), \
         patch.object(helper, "get_setting_value", return_value=False):
        assert helper.get_setting_value_fresh("LDAP_enabled") is True


def test_no_override_present_falls_through_to_the_direct_app_conf_read():
    """The common case (no app_conf_override.json, or it doesn't mention
    this key) must still use the direct app.conf read exactly as before -
    the override check is an extra precedence layer, not a replacement."""
    with patch.object(helper, "_read_app_conf_override", return_value={}), \
         patch.object(helper, "read_config_file", return_value={"LDAP_enabled": True}), \
         patch.object(helper, "get_setting_value", return_value=False):
        assert helper.get_setting_value_fresh("LDAP_enabled") is True
