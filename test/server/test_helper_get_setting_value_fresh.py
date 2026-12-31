"""
Regression test for get_setting_value_fresh()/get_setting_values_fresh()
(server/helper.py):

use_cache=False alone does not make get_setting_value() instantly reflect a
just-written app.conf change - it only skips SETTINGS_SECONDARYCACHE, not
the conf.mySettings snapshot underneath it, which is refreshed only by the
main loop's own periodic importConfigs() cycle. Confirmed live that this
snapshot can lag a just-saved app.conf change by minutes under load.
get_setting_value_fresh() reads app.conf directly instead, for settings
where that lag is a real, security-relevant problem (SETPWD_password,
SETPWD_enable_password, LDAP_enabled, LDAP_*, CORS_ORIGINS).

Every test that doesn't itself exercise the APP_CONF_OVERRIDE precedence
patches _read_app_conf_override() to return {} - a real app_conf_override.json
on the machine running these tests (APP_CONF_OVERRIDE is a real, documented
deployment mechanism, not a test-only concept) would otherwise let its
contents silently answer these calls before either mock below is ever
reached, independent of this file's own intent.

    pytest test/server/test_helper_get_setting_value_fresh.py -v
"""

import os
import sys
from unittest.mock import patch

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "server"))

import conf  # noqa: E402
import helper  # noqa: E402

_BOOLEAN_SET_TYPE = {"dataType": "boolean", "elements": [{"elementType": "input", "elementOptions": [{"type": "checkbox"}], "transformers": []}]}


def _fake_plugin_configs(prefix, function, default_value):
    """A get_plugins_configs()-shaped fixture with a single boolean setting,
    for mocking the registered-default lookup without real plugin folders."""
    return [{"unique_prefix": prefix, "settings": [{"function": function, "type": _BOOLEAN_SET_TYPE, "default_value": default_value}]}]


def test_reads_app_conf_directly_not_the_stale_conf_mysettings_path():
    """Mocking get_setting_value() to the *opposite* answer than the
    direct file read proves this function actually uses the fresh read
    for its real decision, not the cached conf.mySettings-backed path."""
    with patch.object(helper, "_read_app_conf_override", return_value={}), \
         patch.object(helper, "read_config_file", return_value={"SETPWD_enable_password": True}), \
         patch.object(helper, "get_setting_value", return_value=False):
        assert helper.get_setting_value_fresh("SETPWD_enable_password") is True


def test_falls_back_to_get_setting_value_on_file_read_failure():
    """A transient failure reading app.conf directly (e.g. saveSettings()
    briefly truncating it mid-rewrite) must fall back to
    get_setting_value(), not raise."""
    with patch.object(helper, "_read_app_conf_override", return_value={}), \
         patch.object(helper, "read_config_file", side_effect=OSError("boom")), \
         patch.object(helper, "get_setting_value", return_value="fallback-value") as mock_fallback:
        assert helper.get_setting_value_fresh("SETPWD_password", default="") == "fallback-value"
    mock_fallback.assert_called_once_with("SETPWD_password", "", use_cache=True)


def test_resolves_the_registered_default_when_key_is_absent_from_app_conf():
    """A key genuinely missing from the direct read (not a read failure)
    must resolve to its config.json-declared default, not fall through to
    get_setting_value() or get_setting() - both of those are populated by
    the same ccd() import cycle that rebuilds conf.mySettings, so both can
    carry a stale pre-removal value for a key that was just removed from
    app.conf (see the dedicated staleness test below, which proves this
    end-to-end rather than just asserting a mock wasn't called). This is
    also the behavior that protects against app.conf being observed
    mid-truncation during a settings save (saveSettings() truncates the
    whole file before writing its replacement): compile("") succeeds with
    an empty dict rather than raising, so every key looks "absent", not
    "failed to read"."""
    with patch.object(helper, "_read_app_conf_override", return_value={}), \
         patch.object(helper, "read_config_file", return_value={"UNRELATED_OTHER_KEY": "x"}), \
         patch("utils.plugin_utils.get_plugins_configs", return_value=_fake_plugin_configs("LDAP", "enabled", False)), \
         patch.object(helper, "get_setting_value") as mock_get_setting_value, \
         patch.object(helper, "get_setting") as mock_get_setting:
        assert helper.get_setting_value_fresh("LDAP_enabled", default="x") is False
    mock_get_setting_value.assert_not_called()
    mock_get_setting.assert_not_called()


def test_falls_back_to_the_passed_default_when_key_is_not_even_a_registered_setting():
    """A key absent from app.conf AND unknown to any plugin's config.json
    (no registered default to resolve) must fall back to the caller's own
    *default* argument, not None and not get_setting_value()."""
    with patch.object(helper, "_read_app_conf_override", return_value={}), \
         patch.object(helper, "read_config_file", return_value={"UNRELATED_OTHER_KEY": "x"}), \
         patch("utils.plugin_utils.get_plugins_configs", return_value=_fake_plugin_configs("LDAP", "enabled", False)), \
         patch.object(helper, "get_setting_value") as mock_fallback:
        assert helper.get_setting_value_fresh("NOT_A_REAL_SETTING", default="x") == "x"
    mock_fallback.assert_not_called()


def test_resolves_the_registered_default_not_a_stale_conf_mysettings_value():
    """Regression for a key that WAS set and then removed from app.conf -
    distinct from the merely-never-set case above. conf.mySettings AND
    get_setting()'s table_settings.json export are both rebuilt by the
    same ccd() import cycle, so both can still carry the key's stale
    pre-removal value (True) well after the direct read above already
    confirmed it's gone from app.conf - get_setting_value() would return
    that stale True outright, and (before this fix) so would the
    get_setting()-based resolver. This exercises the real
    get_setting_value() and get_setting() (not mocked away) against a
    stale conf.mySettings/table_settings.json pair both still holding
    True, to prove the fix gets the registered default (False) from
    config.json independently of either."""
    stale_entry = ("LDAP_enabled", "config", "General", str(_BOOLEAN_SET_TYPE), "", True, "", "", False)
    stale_exported_setting = {"setType": str(_BOOLEAN_SET_TYPE), "setValue": True, "setOverriddenByEnv": False}
    with patch.object(helper, "_read_app_conf_override", return_value={}), \
         patch.object(helper, "read_config_file", return_value={"UNRELATED_OTHER_KEY": "x"}), \
         patch.object(conf, "mySettings", [stale_entry]), \
         patch.object(helper, "get_setting", return_value=stale_exported_setting), \
         patch("utils.plugin_utils.get_plugins_configs", return_value=_fake_plugin_configs("LDAP", "enabled", False)):
        assert helper.get_setting_value_fresh("LDAP_enabled") is False
        assert helper.get_setting_values_fresh(["LDAP_enabled"], fallback_to_cache=False) == {"LDAP_enabled": False}


def test_an_empty_but_successfully_parsed_app_conf_is_treated_as_a_read_failure():
    """Security regression: saveSettings()'s single-file-bind-mount fallback
    (front/php/server/util.php) truncates app.conf in place before writing
    its replacement - a reader catching that window sees a successful parse
    of zero bytes, i.e. compile("") succeeding with an empty dict, not an
    exception. Before this fix, every key "looked absent" from that empty
    dict and resolved to its registered default - for
    SETPWD_enable_password/LDAP_enabled, both False, which makes the
    password-protected-login-gate caller (_is_password_protection_enabled())
    issue a credential-free admin session during a race on a settings save
    that has nothing to do with either setting. An empty parse must be
    treated the same as a genuine read failure instead: with
    fallback_to_cache=False, that's None (fail closed), never a registered
    default resolved from a config this code can't actually trust is
    complete."""
    with patch.object(helper, "_read_app_conf_override", return_value={}), \
         patch.object(helper, "read_config_file", return_value={}), \
         patch("utils.plugin_utils.get_plugins_configs") as mock_get_plugins_configs:
        values = helper.get_setting_values_fresh(
            ["SETPWD_enable_password", "LDAP_enabled"],
            fallback_to_cache=False,
        )
    assert values == {"SETPWD_enable_password": None, "LDAP_enabled": None}
    mock_get_plugins_configs.assert_not_called()


def test_an_empty_app_conf_falls_back_to_the_cache_when_fallback_is_allowed():
    """Same empty-parse scenario as above, but with the ordinary
    fallback_to_cache=True default - some current answer (the cached one)
    beats none for a non-security-critical caller, same as any other read
    failure."""
    with patch.object(helper, "_read_app_conf_override", return_value={}), \
         patch.object(helper, "read_config_file", return_value={}), \
         patch.object(helper, "get_setting_value", return_value="from-cache") as mock_fallback:
        values = helper.get_setting_values_fresh(["SETPWD_enable_password"], defaults={"SETPWD_enable_password": "x"})
    assert values == {"SETPWD_enable_password": "from-cache"}
    mock_fallback.assert_called_once_with("SETPWD_enable_password", "x", use_cache=True)


def test_registry_is_built_at_most_once_per_batch_call_not_once_per_key():
    """Performance regression: get_plugins_configs() opens and parses every
    plugin's config.json on every call - resolving N absent keys in one
    get_setting_values_fresh() call must scan the plugin directory once,
    not N times."""
    with patch.object(helper, "_read_app_conf_override", return_value={}), \
         patch.object(helper, "read_config_file", return_value={"UNRELATED_OTHER_KEY": "x"}), \
         patch("utils.plugin_utils.get_plugins_configs", return_value=[
             {"unique_prefix": "SETPWD", "settings": [{"function": "enable_password", "type": _BOOLEAN_SET_TYPE, "default_value": False}]},
             {"unique_prefix": "LDAP", "settings": [{"function": "enabled", "type": _BOOLEAN_SET_TYPE, "default_value": False}]},
         ]) as mock_get_plugins_configs:
        values = helper.get_setting_values_fresh(["SETPWD_enable_password", "LDAP_enabled"])
    assert values == {"SETPWD_enable_password": False, "LDAP_enabled": False}
    mock_get_plugins_configs.assert_called_once()


def test_registry_is_never_built_when_no_key_in_the_batch_needs_it():
    """The common case - every requested key actually present in app.conf -
    must not pay get_plugins_configs()'s disk-scan cost at all."""
    with patch.object(helper, "_read_app_conf_override", return_value={}), \
         patch.object(helper, "read_config_file", return_value={"SETPWD_enable_password": True, "LDAP_enabled": False}), \
         patch("utils.plugin_utils.get_plugins_configs") as mock_get_plugins_configs:
        values = helper.get_setting_values_fresh(["SETPWD_enable_password", "LDAP_enabled"])
    assert values == {"SETPWD_enable_password": True, "LDAP_enabled": False}
    mock_get_plugins_configs.assert_not_called()


def test_cors_origins_core_default_resolves_without_a_plugin_config_json():
    """CORS_ORIGINS is registered directly via ccd() in
    server/initialise.py's register_cors_origins_setting(), not through any
    plugin's config.json - _registered_defaults_by_key() must special-case
    it (CORS_ORIGINS_DEFAULT) rather than resolving to the caller's own
    (here, the empty-string) default when get_plugins_configs() has no
    entry for it at all."""
    with patch.object(helper, "_read_app_conf_override", return_value={}), \
         patch.object(helper, "read_config_file", return_value={"UNRELATED_OTHER_KEY": "x"}), \
         patch("utils.plugin_utils.get_plugins_configs", return_value=[]):
        assert helper.get_setting_value_fresh("CORS_ORIGINS") == ["*"]


def test_use_cache_parameter_is_forwarded_to_the_fallback():
    """use_cache must still reach get_setting_value() on the fallback
    path - this function's own freshness guarantee is orthogonal to that
    flag, not a silent override of it."""
    with patch.object(helper, "_read_app_conf_override", return_value={}), \
         patch.object(helper, "read_config_file", side_effect=OSError("boom")), \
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
    app.conf line at all). No registered setting (get_setting() returns
    None) means no type to convert against, so the override's raw value
    is returned as-is."""
    with patch.object(helper, "_read_app_conf_override", return_value={"LDAP_enabled": True}), \
         patch.object(helper, "get_setting", return_value=None), \
         patch.object(helper, "read_config_file", return_value={"LDAP_enabled": False}), \
         patch.object(helper, "get_setting_value", return_value=False):
        assert helper.get_setting_value_fresh("LDAP_enabled") is True


def test_an_app_conf_override_string_value_is_converted_through_the_settings_type():
    """A string override value (e.g. "false", the shape APP_CONF_OVERRIDE's
    JSON commonly carries for a boolean setting) must be converted through
    the setting's own registered type before being returned, not handed
    back raw - bool("false") is True in Python, which would silently
    invert a boolean setting an operator explicitly disabled via override.
    This is the exact conversion get_setting_value() already applies to
    every other source (conf.mySettings, table_settings.json)."""
    boolean_set_type = '{"dataType": "boolean", "elements": [{"elementType": "input", "elementOptions": [{"type": "checkbox"}], "transformers": []}]}'
    with patch.object(helper, "_read_app_conf_override", return_value={"SETPWD_enable_password": "false"}), \
         patch.object(helper, "get_setting", return_value={"setType": boolean_set_type}):
        assert helper.get_setting_value_fresh("SETPWD_enable_password") is False


def test_no_override_present_falls_through_to_the_direct_app_conf_read():
    """The common case (no app_conf_override.json, or it doesn't mention
    this key) must still use the direct app.conf read exactly as before -
    the override check is an extra precedence layer, not a replacement."""
    with patch.object(helper, "_read_app_conf_override", return_value={}), \
         patch.object(helper, "read_config_file", return_value={"LDAP_enabled": True}), \
         patch.object(helper, "get_setting_value", return_value=False):
        assert helper.get_setting_value_fresh("LDAP_enabled") is True


def test_get_setting_values_fresh_resolves_every_key_from_one_snapshot():
    """get_setting_values_fresh() must read app.conf exactly once for the
    whole batch, not once per key - the single-snapshot guarantee is the
    entire point (see its own docstring): a settings save landing between
    two independent per-key reads could otherwise combine an old value for
    one key with a new value for another."""
    with patch.object(helper, "_read_app_conf_override", return_value={}), \
         patch.object(helper, "read_config_file", return_value={"SETPWD_enable_password": True, "LDAP_enabled": False}) as mock_read:
        values = helper.get_setting_values_fresh(["SETPWD_enable_password", "LDAP_enabled"])
    assert values == {"SETPWD_enable_password": True, "LDAP_enabled": False}
    mock_read.assert_called_once()


def test_get_setting_values_fresh_falls_back_per_key_on_read_failure():
    """A failed direct read must fall every key in the batch back to
    get_setting_value(), each with its own default - not just the first key
    or a single shared default. Uses two different defaults and has the
    mock echo the default it actually received, rather than a fixed
    "fallback-{key}" string independent of it, so a function that discarded
    the supplied defaults and fell back to one hardcoded value instead would
    fail this test."""
    with patch.object(helper, "_read_app_conf_override", return_value={}), \
         patch.object(helper, "read_config_file", side_effect=OSError("boom")), \
         patch.object(helper, "get_setting_value", side_effect=lambda key, default="", use_cache=True: f"fallback-{key}-{default}"):
        values = helper.get_setting_values_fresh(
            ["SETPWD_enable_password", "LDAP_enabled"],
            defaults={"SETPWD_enable_password": False, "LDAP_enabled": "ldap-default"},
        )
    assert values == {
        "SETPWD_enable_password": "fallback-SETPWD_enable_password-False",
        "LDAP_enabled": "fallback-LDAP_enabled-ldap-default",
    }


def test_get_setting_values_fresh_returns_none_per_key_on_read_failure_when_fallback_disabled():
    """fallback_to_cache=False is for a security-critical comparison (e.g.
    validating a session's policy fingerprint) where falling back to a
    possibly-stale cached value would be actively misleading - a failed
    direct read must yield None per key instead of silently resolving to
    get_setting_value()'s answer. get_setting_value() must not even be
    called on this path."""
    with patch.object(helper, "_read_app_conf_override", return_value={}), \
         patch.object(helper, "read_config_file", side_effect=OSError("boom")), \
         patch.object(helper, "get_setting_value") as mock_fallback:
        values = helper.get_setting_values_fresh(
            ["SETPWD_enable_password", "LDAP_enabled"],
            fallback_to_cache=False,
        )
    assert values == {"SETPWD_enable_password": None, "LDAP_enabled": None}
    mock_fallback.assert_not_called()


def test_get_setting_values_fresh_resolves_a_key_genuinely_absent_from_app_conf_even_with_fallback_disabled():
    """A key that is simply never written to app.conf (e.g. LDAP_enabled on
    a fresh install - back/app.conf's own template ships with neither
    LDAP_enabled nor SETPWD_enable_password present at all) is not a
    staleness risk the way a read failure is: the file was read
    successfully and completely, so "absent" is the real, current answer,
    not a stale one. This must resolve through the registered-default
    pipeline (config.json via get_plugins_configs(), not get_setting_value()
    or get_setting() - see server/helper.py's _registered_default_value()
    for why) regardless of fallback_to_cache - returning None here would
    make every session fail validation on any installation that has never
    saved these settings at least once."""
    with patch.object(helper, "_read_app_conf_override", return_value={}), \
         patch.object(helper, "read_config_file", return_value={"UNRELATED_OTHER_KEY": "x"}), \
         patch("utils.plugin_utils.get_plugins_configs", return_value=_fake_plugin_configs("SETPWD", "enable_password", False)), \
         patch.object(helper, "get_setting_value") as mock_fallback:
        values = helper.get_setting_values_fresh(
            ["SETPWD_enable_password"],
            defaults={"SETPWD_enable_password": False},
            fallback_to_cache=False,
        )
    assert values == {"SETPWD_enable_password": False}
    mock_fallback.assert_not_called()


def test_get_setting_values_fresh_still_fails_closed_on_a_genuine_read_failure_with_fallback_disabled():
    """Unlike a merely-absent key, a read that actually failed (app.conf
    unreadable, mid-rewrite, malformed) cannot be trusted to reflect the
    current state - this is the real staleness risk fallback_to_cache=False
    exists for, so it alone must still yield None instead of falling back
    to get_setting_value()."""
    with patch.object(helper, "_read_app_conf_override", return_value={}), \
         patch.object(helper, "read_config_file", side_effect=OSError("boom")), \
         patch.object(helper, "get_setting_value") as mock_fallback:
        values = helper.get_setting_values_fresh(
            ["SETPWD_enable_password"],
            fallback_to_cache=False,
        )
    assert values == {"SETPWD_enable_password": None}
    mock_fallback.assert_not_called()


def test_get_setting_value_fresh_delegates_to_the_batch_function():
    """get_setting_value_fresh() is a thin single-key convenience over
    get_setting_values_fresh() - this is what keeps the two from drifting
    into two separate, parallel implementations of the same override/
    direct-read/fallback logic."""
    with patch.object(helper, "get_setting_values_fresh", return_value={"SETPWD_password": "abc123"}) as mock_batch:
        assert helper.get_setting_value_fresh("SETPWD_password", default="", use_cache=False) == "abc123"
    mock_batch.assert_called_once_with(["SETPWD_password"], defaults={"SETPWD_password": ""}, use_cache=False)
