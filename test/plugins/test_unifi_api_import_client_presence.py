"""
Regression tests for unifi_api_import.py's client-presence opt-out
(UNIFIAPI_CLIENT_PRESENCE). The UniFi Site Manager API's /clients
endpoint can intermittently list a client that is genuinely absent (observed
on a real instance: ARPSCAN correctly tracked a device as absent for hours
while UNIFIAPI flip-flopped, producing false "Down Reconnected" notifications).
This setting lets a client row stop asserting presence at all, while leaving
infrastructure (AP/switch) rows unaffected.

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


_SITE_CONFIG = {
    "UNIFIAPI_site_name": "Example",
    "UNIFIAPI_base_url": "https://unifi.example.com/",
    "UNIFIAPI_api_version": "v1",
    "UNIFIAPI_api_key": "sk-live-not-a-real-key",
    "UNIFIAPI_verify_ssl": True,
}

_get_setting_value_calls = []
_client_presence_enabled = True  # mutated per test


def _fake_get_setting_value(key):
    _get_setting_value_calls.append(key)
    if key == "UNIFIAPI_sites":
        return [object()]
    if key == "TIMEZONE":
        return "UTC"
    if key == "UNIFIAPI_CLIENT_PRESENCE":
        return _client_presence_enabled
    return ""


def _fake_api(**_kwargs):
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
    api.get_clients.return_value = {
        "data": [{
            "macAddress": "08:3f:21:3d:eb:bd",
            "ipAddress": "192.168.1.106",
            "name": "motorola-edge-50-neo",
            "connectedAt": "2026-12-20T15:15:38+11:00",
            "uplinkDeviceId": "ap1",
        }]
    }
    return api


_stub("pytz", timezone=lambda tz: tz)
_stub("conf", tz=None)
_stub("const", logPath=_tmp_log)
_stub(
    "plugin_helper",
    Plugin_Objects=lambda *a, **k: _FakePluginObjects(),
    ScanFields=_FakeScanFields,
    decode_settings_base64=lambda raw: dict(_SITE_CONFIG),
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


def _run(client_presence_enabled):
    global _client_presence_enabled
    _client_presence_enabled = client_presence_enabled
    _FakePluginObjects.calls.clear()
    _get_setting_value_calls.clear()
    unifi_api_import.main()
    return _FakePluginObjects.calls


def _call_for_mac(calls, mac):
    matches = [c for c in calls if c.get("primaryId") == mac]
    assert len(matches) == 1, f"expected exactly one add_object() call for {mac}, got {len(matches)}"
    return matches[0]


def test_client_row_gets_presence_true_by_default():
    """A client row's scan_fields.presence is True when the setting is on
    (the default), matching today's unconditional-presence behavior."""
    calls = _run(client_presence_enabled=True)
    call = _call_for_mac(calls, "08:3f:21:3d:eb:bd")
    assert call["scan_fields"].presence is True


def test_client_row_gets_presence_false_when_setting_disabled():
    """A client row's scan_fields.presence is False when the setting is
    turned off, so it no longer asserts presence on its own."""
    calls = _run(client_presence_enabled=False)
    call = _call_for_mac(calls, "08:3f:21:3d:eb:bd")
    assert call["scan_fields"].presence is False


@pytest.mark.parametrize("client_presence_enabled", [True, False])
def test_infrastructure_row_scan_fields_is_always_none(client_presence_enabled):
    """An AP/switch row's scan_fields stays None regardless of the setting -
    infrastructure devices are never affected by this toggle."""
    calls = _run(client_presence_enabled=client_presence_enabled)
    call = _call_for_mac(calls, "aa:bb:cc:dd:ee:01")
    assert call["scan_fields"] is None


def test_setting_read_exactly_once_per_run():
    """The setting is read once per main() call, not once per device."""
    _run(client_presence_enabled=True)
    assert _get_setting_value_calls.count("UNIFIAPI_CLIENT_PRESENCE") == 1
