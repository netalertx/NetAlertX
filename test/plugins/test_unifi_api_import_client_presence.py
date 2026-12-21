"""
Regression tests for unifi_api_import.py's per-site client-presence opt-out
(UNIFIAPI_client_presence, nested in each UNIFIAPI_sites entry alongside
UNIFIAPI_verify_ssl). The UniFi Site Manager API's /clients endpoint can
intermittently list a client that is genuinely absent (observed on a real
instance: ARPSCAN correctly tracked a device as absent for hours while
UNIFIAPI flip-flopped, producing false "Down Reconnected" notifications).
This setting lets one site's client rows stop asserting presence, while
leaving other sites and all infrastructure (AP/switch) rows unaffected -
per-site because the flakiness is a property of that site's own controller,
not a property of the plugin as a whole.

Run from inside the NetAlertX container, or locally - NetAlertX-specific
modules are stubbed out automatically before the script is imported, same
pattern as test_unifi_api_import_credential_logging.py.

    pytest test/plugins/test_unifi_api_import_client_presence.py -v
"""

import dataclasses
import os
import sys
import tempfile
import types
from typing import Optional
from unittest.mock import MagicMock

import pytest

_tmp_log = tempfile.mkdtemp()

# Saves whatever was in sys.modules[name] before stubbing (None if nothing
# was there), restored in the finally block below - see
# test_unifi_api_import_credential_logging.py for why this must always
# replace-then-restore rather than skip-if-present.
_stub_originals = {}


def _stub(name: str, **attrs):
    _stub_originals[name] = sys.modules.get(name)
    mod = types.ModuleType(name)
    for k, v in attrs.items():
        setattr(mod, k, v)
    sys.modules[name] = mod


@dataclasses.dataclass
class _FakeScanFields:
    """Minimal stand-in for plugin_helper.ScanFields - same field names,
    no behavior - avoids needing the real plugin_helper module's own
    import-time config-file dependency just to check which fields a test
    passed."""
    presence: Optional[bool] = None
    createsDevice: Optional[bool] = None
    notificationMode: Optional[str] = None
    site: Optional[str] = None
    parentMAC: Optional[str] = None
    parentPort: Optional[str] = None
    vendor: Optional[str] = None
    name: Optional[str] = None
    type: Optional[str] = None
    ssid: Optional[str] = None
    vlan: Optional[str] = None
    lastConnection: Optional[str] = None
    lastQuery: Optional[str] = None
    syncHubNode: Optional[str] = None


class _FakePluginObjects:
    """Captures every add_object() call's kwargs for inspection, instead
    of a bare MagicMock() that would discard them."""

    calls = []

    def __init__(self, *_args, **_kwargs):
        pass

    def add_object(self, **kwargs):
        _FakePluginObjects.calls.append(kwargs)

    def write_result_file(self):
        pass


def _site_config(name="Example", api_key="sk-live-not-a-real-key", **overrides):
    """A decoded UNIFIAPI_sites entry. UNIFIAPI_client_presence is omitted
    unless passed explicitly in overrides, so tests can exercise both the
    "key present" and "key absent, falls back to default" cases."""
    config = {
        "UNIFIAPI_site_name": name,
        "UNIFIAPI_base_url": "https://unifi.example.com/",
        "UNIFIAPI_api_version": "v1",
        "UNIFIAPI_api_key": api_key,
        "UNIFIAPI_verify_ssl": True,
    }
    config.update(overrides)
    return config


# Maps a site_config's own UNIFIAPI_api_key (unique per site in these tests)
# to the raw "encoded" value main() iterates over, and to the decoded dict
# decode_settings_base64() should return for it - lets decode_settings_base64
# behave differently per site, matching the real one-dict-per-site contract.
_RAW_TO_DECODED = {}

# Maps a site's api_key to the client MAC/data get_clients() should return
# for that site - lets one fake SiteManagerAPI instance return different
# data depending on which site_config constructed it.
_API_KEY_TO_CLIENT = {}

_get_setting_value_calls = []


def _fake_get_setting_value(key):
    _get_setting_value_calls.append(key)
    if key == "UNIFIAPI_sites":
        return list(_RAW_TO_DECODED.keys())
    if key == "TIMEZONE":
        return "UTC"
    return ""


def _fake_decode_settings_base64(raw):
    return dict(_RAW_TO_DECODED[raw])


def _fake_api(**kwargs):
    api_key = kwargs.get("api_key")
    client = _API_KEY_TO_CLIENT.get(api_key, {
        "macAddress": "08:3f:21:3d:eb:bd",
        "ipAddress": "192.168.1.106",
        "name": "motorola-edge-50-neo",
        "connectedAt": "2026-12-20T15:15:38+11:00",
        "uplinkDeviceId": "ap1",
    })

    api = MagicMock()
    api.get_sites.return_value = {"data": [{"id": "site1", "name": "Example"}]}
    api.get_networks.return_value = {"data": []}
    api.get_wifi_broadcasts.return_value = {"data": []}
    api.get_wans.return_value = {"data": []}
    api.get_unifi_devices.return_value = {
        "data": [{
            "id": "ap1",
            "macAddress": "aa:bb:cc:dd:ee:01",
            "ipAddress": "192.168.1.1",
            "name": "Living Room AP",
            "features": ["accessPoint"],
            "uplinkDeviceId": None,
        }]
    }
    api.get_clients.return_value = {"data": [client]}
    return api


_stub("pytz", timezone=lambda tz: tz)
_stub("conf", tz=None)
_stub("const", logPath=_tmp_log)
_stub(
    "plugin_helper",
    Plugin_Objects=lambda *a, **k: _FakePluginObjects(),
    ScanFields=_FakeScanFields,
    decode_settings_base64=_fake_decode_settings_base64,
)
_stub("logger", mylog=lambda *a, **k: None, Logger=MagicMock)
_stub(
    "helper",
    get_setting_value=_fake_get_setting_value,
    hide_string=lambda s: s[0] + "*" * (len(s) - 2) + s[-1],
)
_stub("unifi_sm_api")
_stub("unifi_sm_api.api", SiteManagerAPI=_fake_api)

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "server", "plugins", "unifi_api_import"))

try:
    import unifi_api_import  # noqa: E402
finally:
    for _name, _original in _stub_originals.items():
        if _original is None:
            sys.modules.pop(_name, None)
        else:
            sys.modules[_name] = _original
    # unifi_api_import.py's own `from helper import get_setting_value` etc.
    # bind to whichever stub was active at import time - if left cached in
    # sys.modules, a sibling test file's later `import unifi_api_import`
    # gets this same object (Python doesn't re-execute an already-imported
    # module), silently running against this file's stubs instead of its
    # own. Popping it forces a fresh, correctly-bound import next time.
    sys.modules.pop("unifi_api_import", None)


def _run(raw_to_decoded, api_key_to_client=None):
    """Run main() against the given {raw_site_entry: decoded_config} map,
    returning every add_object() call made."""
    _RAW_TO_DECODED.clear()
    _RAW_TO_DECODED.update(raw_to_decoded)
    _API_KEY_TO_CLIENT.clear()
    _API_KEY_TO_CLIENT.update(api_key_to_client or {})
    _FakePluginObjects.calls.clear()
    _get_setting_value_calls.clear()
    unifi_api_import.main()
    return _FakePluginObjects.calls


def _call_for_mac(calls, mac):
    matches = [c for c in calls if c.get("primaryId") == mac]
    assert len(matches) == 1, f"expected exactly one add_object() call for {mac}, got {len(matches)}"
    return matches[0]


def test_client_row_gets_presence_true_when_site_enables_it():
    """A client row's scan_fields.presence is True when that site's
    UNIFIAPI_client_presence is on."""
    calls = _run({"site_a": _site_config(UNIFIAPI_client_presence=True)})
    call = _call_for_mac(calls, "08:3f:21:3d:eb:bd")
    assert call["scan_fields"].presence is True


def test_client_row_gets_presence_false_when_site_disables_it():
    """A client row's scan_fields.presence is False when that site's
    UNIFIAPI_client_presence is off."""
    calls = _run({"site_a": _site_config(UNIFIAPI_client_presence=False)})
    call = _call_for_mac(calls, "08:3f:21:3d:eb:bd")
    assert call["scan_fields"].presence is False


def test_client_presence_defaults_to_true_when_key_is_absent():
    """A site saved before this field existed (no UNIFIAPI_client_presence
    key in its decoded config at all) keeps today's unconditional-presence
    behavior."""
    calls = _run({"site_a": _site_config()})  # no UNIFIAPI_client_presence key
    call = _call_for_mac(calls, "08:3f:21:3d:eb:bd")
    assert call["scan_fields"].presence is True


@pytest.mark.parametrize("client_presence", [True, False])
def test_infrastructure_row_scan_fields_is_always_none(client_presence):
    """An AP/switch row's scan_fields stays None regardless of the site's
    setting - infrastructure devices are never affected by this toggle."""
    calls = _run({"site_a": _site_config(UNIFIAPI_client_presence=client_presence)})
    call = _call_for_mac(calls, "aa:bb:cc:dd:ee:01")
    assert call["scan_fields"] is None


def test_two_sites_use_their_own_independent_setting():
    """The actual point of making this per-site: one site with the setting
    on and another with it off, in the same run, each only affect their own
    devices - neither leaks into the other."""
    calls = _run(
        raw_to_decoded={
            "site_enabled": _site_config(
                name="Covered site", api_key="key-enabled", UNIFIAPI_client_presence=True,
            ),
            "site_disabled": _site_config(
                name="Uncovered site", api_key="key-disabled", UNIFIAPI_client_presence=False,
            ),
        },
        api_key_to_client={
            "key-enabled": {
                "macAddress": "aa:11:11:11:11:01", "ipAddress": "192.168.1.101",
                "name": "phone-a", "connectedAt": "", "uplinkDeviceId": "ap1",
            },
            "key-disabled": {
                "macAddress": "bb:22:22:22:22:02", "ipAddress": "192.168.2.102",
                "name": "phone-b", "connectedAt": "", "uplinkDeviceId": "ap1",
            },
        },
    )

    enabled_call = _call_for_mac(calls, "aa:11:11:11:11:01")
    disabled_call = _call_for_mac(calls, "bb:22:22:22:22:02")
    assert enabled_call["scan_fields"].presence is True
    assert disabled_call["scan_fields"].presence is False
