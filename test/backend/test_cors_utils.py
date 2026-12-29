"""
Tests for the shared CORS_ORIGINS parsing both api_server_start.py and
mcp_endpoint.py read from - the single place the setting gets turned into a
list of syntactically-valid origins, so a Settings-UI change reaches both
consumers instead of only the one that happened to read the setting and
not the other that read the raw environment variable directly.
"""

from __future__ import annotations

import os
import sys

import pytest

INSTALL_PATH = os.getenv("NETALERTX_APP", "/app")
sys.path.extend([f"{INSTALL_PATH}/server", f"{INSTALL_PATH}/server/plugins"])

import conf  # noqa: E402
from api_server import cors_utils  # noqa: E402
from api_server import api_server_start  # noqa: E402


@pytest.fixture(autouse=True)
def isolated_settings(monkeypatch):
    """Clear conf.mySettings/mySettingsSQLsafe so no test observes another's leftover state.

    Also clears a real CORS_ORIGINS env var, if this process happens to be
    running with one set - parse_configured_origins() now checks it first
    (see test_env_var_wins_outright_over_the_saved_setting below), so a
    stray value here would otherwise leak into every other test in this
    file that doesn't itself care about the env var.
    """
    monkeypatch.setattr(conf, "mySettings", [])
    monkeypatch.setattr(conf, "mySettingsSQLsafe", [])
    monkeypatch.delenv("CORS_ORIGINS", raising=False)


def test_env_var_wins_outright_over_the_saved_setting(monkeypatch):
    """register_cors_origins_setting() (server/initialise.py) gives the
    CORS_ORIGINS environment variable outright precedence over whatever's
    saved in Settings/app.conf - get_setting_value_fresh()'s direct
    app.conf read can't see that precedence on its own, since the env var
    is never written back into app.conf (same blind spot as the separate
    APP_CONF_OVERRIDE mechanism). Setting a saved value that disagrees
    with the env var proves the env var is actually checked first, not
    just coincidentally equal."""
    monkeypatch.setenv("CORS_ORIGINS", "https://env.example.com")
    monkeypatch.setattr(cors_utils, "get_setting_value_fresh", lambda key, use_cache=True: ["https://saved.example.com"])
    assert cors_utils.parse_configured_origins() == ["https://env.example.com"]


def test_no_env_var_falls_through_to_the_saved_setting(monkeypatch):
    """The common case (no CORS_ORIGINS env var set at all) must still use
    the saved-setting path exactly as before - the env-var check is an
    extra precedence layer, not a replacement."""
    monkeypatch.setattr(cors_utils, "get_setting_value_fresh", lambda key, use_cache=True: ["https://saved.example.com"])
    assert cors_utils.parse_configured_origins() == ["https://saved.example.com"]


def test_parses_a_real_list_value(monkeypatch):
    """A well-formed list value parses straight through, trailing slashes stripped."""
    monkeypatch.setattr(cors_utils, "get_setting_value_fresh", lambda key, use_cache=True: ["http://a.example.com", "http://b.example.com/"])
    assert cors_utils.parse_configured_origins() == ["http://a.example.com", "http://b.example.com"]


def test_parses_a_comma_separated_string_value(monkeypatch):
    """ccd()'s own env-override path can still arrive as a raw string."""
    monkeypatch.setattr(cors_utils, "get_setting_value_fresh", lambda key, use_cache=True: "http://a.example.com, http://b.example.com")
    assert cors_utils.parse_configured_origins() == ["http://a.example.com", "http://b.example.com"]


def test_keeps_the_wildcard_entry_itself_but_drops_malformed_ones(monkeypatch):
    """Wildcard policy belongs to each caller, not this shared parse step."""
    monkeypatch.setattr(cors_utils, "get_setting_value_fresh", lambda key, use_cache=True: ["*", "not-a-url", "", "http://ok.example.com"])
    assert cors_utils.parse_configured_origins() == ["*", "http://ok.example.com"]


def test_a_non_list_non_string_value_parses_to_empty(monkeypatch):
    """A setting value that is neither a list nor a string (e.g. None) parses to no origins at all."""
    monkeypatch.setattr(cors_utils, "get_setting_value_fresh", lambda key, use_cache=True: None)
    assert cors_utils.parse_configured_origins() == []


def test_reads_via_get_setting_value_fresh_not_a_stale_cache(monkeypatch):
    """mcp_endpoint.py calls this on every /mcp request, not just once at
    startup like the general CORS policy does - a stale cached read would
    mean a Settings-UI change to CORS_ORIGINS never reaches the MCP Origin
    check, contradicting that endpoint's own docstring claim of live updates.
    use_cache=False alone isn't sufficient for that (see
    get_setting_value_fresh()'s own docstring), so this must go through
    get_setting_value_fresh(), not a plain get_setting_value() call.
    """
    calls = []

    def fake_get_setting_value(key, **kwargs):
        """Record every key read, always returning the wildcard origin."""
        calls.append(key)
        return ["*"]

    monkeypatch.setattr(cors_utils, "get_setting_value_fresh", fake_get_setting_value)
    cors_utils.parse_configured_origins()
    assert calls == ["CORS_ORIGINS"]


# ---------------------------------------------------------------------------
# api_server_start's own policy: fail closed, never silently reopen to the
# permissive default, when an operator's configured value parses to empty.
# ---------------------------------------------------------------------------

def test_an_explicitly_configured_empty_list_denies_all_cross_origin_access(monkeypatch):
    """An operator clearing the list to lock it down must not be read as "unset"."""
    monkeypatch.setattr(cors_utils, "get_setting_value_fresh", lambda key, use_cache=True: [])
    assert api_server_start._resolve_cors_origins() == []


def test_a_malformed_entry_that_parses_to_empty_also_fails_closed(monkeypatch):
    """A scheme-less typo must not silently become the most permissive config."""
    monkeypatch.setattr(cors_utils, "get_setting_value_fresh", lambda key, use_cache=True: ["localhost:5173"])
    assert api_server_start._resolve_cors_origins() == []


def test_the_untouched_ccd_default_still_resolves_to_the_wildcard(monkeypatch):
    """The deliberate staged-rollout default ("*", Decision B) is unaffected - it parses non-empty on its own."""
    monkeypatch.setattr(cors_utils, "get_setting_value_fresh", lambda key, use_cache=True: ["*"])
    assert api_server_start._resolve_cors_origins() == ["*"]
