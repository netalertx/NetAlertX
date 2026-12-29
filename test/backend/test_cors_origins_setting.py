"""
Tests for the CORS_ORIGINS setting's registration and for the session signing
secret deliberately staying outside the settings surface entirely.
"""

from __future__ import annotations

import json
import os
import sys

import pytest

# Register NetAlertX server directory so bare module imports resolve
INSTALL_PATH = os.getenv("NETALERTX_APP", "/app")
sys.path.extend([f"{INSTALL_PATH}/server", f"{INSTALL_PATH}/server/plugins"])

import conf  # noqa: E402
import initialise  # noqa: E402
from auth import session as session_mod  # noqa: E402
from const import apiPath, fullConfFolder, fullConfPath  # noqa: E402

EN_US_JSON = os.path.join(
    INSTALL_PATH, "front", "php", "templates", "language", "en_us.json"
)


@pytest.fixture(autouse=True)
def isolated_settings_lists(monkeypatch):
    """Keep ccd()'s writes to the process-wide settings lists out of other tests."""
    monkeypatch.setattr(conf, "mySettings", [])
    monkeypatch.setattr(conf, "mySettingsSQLsafe", [])
    monkeypatch.delenv("CORS_ORIGINS", raising=False)


def _registered(key):
    """Return the conf.mySettings tuple for *key*, or None."""
    for entry in conf.mySettings:
        if entry[0] == key:
            return entry
    return None


# ---------------------------------------------------------------------------
# Registration and default
# ---------------------------------------------------------------------------

def test_cors_origins_defaults_to_the_permissive_wildcard():
    """A deliberate, staged rollout decision: the default stays "*" this release.

    This is a positive assertion, not an oversight - tightening it is deferred
    so that nothing relying on today's undocumented permissive default breaks
    on upgrade.
    """
    config_dir = {}
    result = initialise.register_cors_origins_setting(config_dir)
    assert result == ["*"]
    assert config_dir.get("CORS_ORIGINS") in (None, ["*"])


def test_cors_origins_is_a_general_group_array_setting():
    """It is a normal Settings-UI-editable value, not an env-var-only one."""
    initialise.register_cors_origins_setting({})
    entry = _registered("CORS_ORIGINS")
    assert entry is not None
    assert entry[6] == "General"
    assert json.loads(entry[3])["dataType"] == "array"


def test_a_saved_value_wins_over_the_default():
    """An operator's saved value is what ccd() resolves to on later starts."""
    config_dir = {"CORS_ORIGINS": ["https://dashboard.example.com"]}
    assert initialise.register_cors_origins_setting(config_dir) == ["https://dashboard.example.com"]


# ---------------------------------------------------------------------------
# Environment override
# ---------------------------------------------------------------------------

def test_environment_variable_wins_over_a_saved_settings_value(monkeypatch):
    """An operator already using the env var keeps working with zero migration."""
    monkeypatch.setenv("CORS_ORIGINS", "https://a.example.com, https://b.example.com/")
    config_dir = {"CORS_ORIGINS": ["https://saved.example.com"]}

    result = initialise.register_cors_origins_setting(config_dir)

    assert result == ["https://a.example.com", "https://b.example.com"]
    assert config_dir["CORS_ORIGINS"] == result
    assert _registered("CORS_ORIGINS")[8] == 1


def test_an_unset_or_blank_environment_variable_does_not_override(monkeypatch):
    """Only a genuinely set variable counts as an override."""
    for blank in ("", "   ", ",,"):
        monkeypatch.setenv("CORS_ORIGINS", blank)
        config_dir = {"CORS_ORIGINS": ["https://saved.example.com"]}
        assert initialise.register_cors_origins_setting(config_dir) == ["https://saved.example.com"]
        assert _registered("CORS_ORIGINS")[8] == 0


# ---------------------------------------------------------------------------
# Settings-UI description
# ---------------------------------------------------------------------------

def test_description_carries_the_sunset_note():
    """The operator sees the sunset warning in Settings, not only in design notes."""
    with open(EN_US_JSON, "r", encoding="utf-8") as handle:
        strings = json.load(handle)

    description = strings["CORS_ORIGINS_description"]
    assert "tightened in a future release" in description
    assert strings["CORS_ORIGINS_name"]


def test_password_setting_description_states_the_api_token_consequence():
    """Disabling the password also removes API_TOKEN's requirement for the cookie path."""
    with open(os.path.join(INSTALL_PATH, "server", "plugins", "set_password", "config.json"), "r", encoding="utf-8") as handle:
        plugin_config = json.load(handle)

    descriptions = {
        setting["function"]: setting["description"][0]["string"]
        for setting in plugin_config["settings"]
    }
    text = descriptions["enable_password"]
    assert "API_TOKEN" in text
    assert "without" in text.lower() or "no longer" in text.lower()


# ---------------------------------------------------------------------------
# The session signing secret stays off the settings surface
# ---------------------------------------------------------------------------

def test_signing_secret_is_never_registered_as_a_setting():
    """ccd() registration is exactly what would leak it over GraphQL's settings field."""
    with open(os.path.join(INSTALL_PATH, "server", "initialise.py"), "r", encoding="utf-8") as handle:
        source = handle.read()
    assert 'ccd(\n        "AUTH_SESSION_SECRET"' not in source
    assert '"AUTH_SESSION_SECRET"' not in source


def test_signing_secret_is_absent_from_the_published_settings_table():
    """table_settings.json is what GraphQL's settings resolver dumps verbatim."""
    settings_file = os.path.join(apiPath, "table_settings.json")
    if not os.path.exists(settings_file):
        pytest.skip("table_settings.json has not been published yet")
    with open(settings_file, "r", encoding="utf-8") as handle:
        published = handle.read()
    assert "AUTH_SESSION_SECRET" not in published
    assert "auth_session_secret" not in published


def test_signing_secret_lives_beside_app_conf_not_inside_it():
    """A value not registered via ccd() cannot survive inside app.conf at all.

    Every Settings save rewrites app.conf from scratch from the registered
    settings only, so any unregistered line in it is silently dropped - the
    secret therefore has to be its own file in the same durable folder.
    """
    secret_path = session_mod.secret_file_path()
    assert secret_path != fullConfPath
    assert os.path.dirname(secret_path) == fullConfFolder.rstrip(os.sep)
