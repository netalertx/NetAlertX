"""
Tests for the omada_sdn_openapi plugin's device/client normalization,
specifically filtering out disconnected devices by status.

Run from inside the NetAlertX container, or locally - NetAlertX-specific
modules are stubbed out automatically before the script is imported.

    pytest test/plugins/test_omada_sdn_openapi.py -v
"""

import importlib.util
import os
import sys
import tempfile
import types
from unittest.mock import MagicMock

_tmp_log = tempfile.mkdtemp()

_stubbed_module_names = []


def _stub(name: str, **attrs):
    """Register an absent dependency stub and track it for cleanup after importing the plugin."""
    if name not in sys.modules:
        mod = types.ModuleType(name)
        for k, v in attrs.items():
            setattr(mod, k, v)
        sys.modules[name] = mod
        _stubbed_module_names.append(name)


_stub("conf")
_stub("const", logPath=_tmp_log)
_stub(
    "plugin_helper",
    Plugin_Objects=MagicMock,
    is_typical_router_ip=lambda ip: False,
    is_mac=lambda v: isinstance(v, str) and len(v.split(":")) == 6,
)
_stub("logger", mylog=lambda *a: None, Logger=MagicMock)
_stub("helper", get_setting_value=lambda k: "UTC" if k == "TIMEZONE" else "")

if "urllib3" not in sys.modules:
    _urllib3 = types.ModuleType("urllib3")
    _urllib3.disable_warnings = lambda *a, **k: None
    _urllib3_exc = types.ModuleType("urllib3.exceptions")
    _urllib3_exc.InsecureRequestWarning = type("InsecureRequestWarning", (Warning,), {})
    _urllib3.exceptions = _urllib3_exc
    sys.modules["urllib3"] = _urllib3
    sys.modules["urllib3.exceptions"] = _urllib3_exc
    _stubbed_module_names.extend(["urllib3", "urllib3.exceptions"])

_stub("requests")

if "packaging" not in sys.modules:
    _packaging = types.ModuleType("packaging")
    _packaging_version = types.ModuleType("packaging.version")
    _packaging_version.Version = lambda v: v
    _packaging_version.InvalidVersion = type("InvalidVersion", (Exception,), {})
    _packaging.version = _packaging_version
    sys.modules["packaging"] = _packaging
    sys.modules["packaging.version"] = _packaging_version
    _stubbed_module_names.extend(["packaging", "packaging.version"])

# omada_sdn_openapi's module file is named "script.py", same as several
# other plugins (e.g. adguard_export) - load it under a private module name
# instead of a plain `import script`, so this test doesn't collide with
# another plugin's test importing its own same-named script.py in the same
# pytest process.
_SCRIPT_PATH = os.path.join(os.path.dirname(__file__), "..", "..", "server", "plugins", "omada_sdn_openapi", "script.py")
_spec = importlib.util.spec_from_file_location("omada_sdn_openapi_script", _SCRIPT_PATH)
script = importlib.util.module_from_spec(_spec)
sys.modules["omada_sdn_openapi_script"] = script
_spec.loader.exec_module(script)

# Stops these fake entries from shadowing the real modules for other test
# files collected later in the same pytest session (script's own
# module-level `from x import y` bindings are already resolved by now).
for _name in _stubbed_module_names:
    sys.modules.pop(_name, None)

OmadaHelper = script.OmadaHelper

_CONNECTED_AP = {
    "mac": "aa:bb:cc:dd:ee:01",
    "ip": "192.168.0.11",
    "name": "office-ap",
    "type": "ap",
    "status": 1,
    "lastSeen": 0,
}

_DISCONNECTED_AP = {
    "mac": "aa:bb:cc:dd:ee:02",
    "ip": "192.168.0.12",
    "name": "garage-ap",
    "type": "ap",
    "status": 0,
    "lastSeen": 0,
}


def test_normalize_data_excludes_disconnected_device_by_default():
    """A disconnected AP/switch must not be reported as a device when offline devices aren't opted in."""
    result = OmadaHelper.normalize_data(
        [_CONNECTED_AP, _DISCONNECTED_AP], "device", "Default", "UTC", include_offline_devices=False
    )

    macs = [entry["mac_address"] for entry in result["response_result"]]
    assert "aa:bb:cc:dd:ee:01" in macs
    assert "aa:bb:cc:dd:ee:02" not in macs


def test_normalize_data_includes_disconnected_device_when_opted_in():
    """Setting include_offline_devices=True should surface disconnected devices too."""
    result = OmadaHelper.normalize_data(
        [_CONNECTED_AP, _DISCONNECTED_AP], "device", "Default", "UTC", include_offline_devices=True
    )

    macs = [entry["mac_address"] for entry in result["response_result"]]
    assert "aa:bb:cc:dd:ee:01" in macs
    assert "aa:bb:cc:dd:ee:02" in macs


def test_normalize_data_client_status_is_not_filtered():
    """The status-based filter only applies to devices - clients are already online-only from the API."""
    client = {
        "mac": "aa:bb:cc:dd:ee:03",
        "ip": "192.168.0.50",
        "name": "laptop",
        "deviceType": "pc",
        "status": 0,
        "lastSeen": 0,
    }

    result = OmadaHelper.normalize_data([client], "client", "Default", "UTC", include_offline_devices=False)

    macs = [entry["mac_address"] for entry in result["response_result"]]
    assert "aa:bb:cc:dd:ee:03" in macs


class _FakeOmadaAPI:
    """Stand-in for OmadaAPI - scripted via the module-level _SCENARIO dict so
    OmadaData.collect_data() can be exercised without real HTTP calls."""

    def __init__(self, options):
        self.controller_version = None

    def authenticate(self):
        return _SCENARIO["auth"]

    def get_controller_status(self):
        return {"response_type": "success", "response_result": {}}

    def populate_sites(self):
        return _SCENARIO["sites"]

    def requested_sites(self):
        return []

    def available_sites(self):
        return {"site-1": "Default"}

    def active_sites(self):
        return _SCENARIO["active_sites"]

    def get_devices(self, site_id):
        return _SCENARIO["devices"]

    def get_clients(self, site_id):
        return _SCENARIO["clients"]


class _FakePluginObjects:
    """Minimal stand-in for Plugin_Objects - tracks add_object() calls so tests
    can assert on how many entries a scenario actually produced."""

    def __init__(self):
        self.objects = []

    def add_object(self, **kwargs):
        self.objects.append(kwargs)

    def __len__(self):
        return len(self.objects)


_SCENARIO = {}

_EMPTY_API_RESULT = {"response_type": "success", "response_result": {"result": {"data": []}}}


def _run_collect_data(scenario):
    global _SCENARIO
    _SCENARIO = scenario

    original_api = script.OmadaAPI
    script.OmadaAPI = _FakeOmadaAPI
    script.OPTIONS = {}
    script.TIMEZONE = "UTC"
    script.INCLUDE_OFFLINE_DEVICES = False
    try:
        return script.OmadaData.collect_data(_FakePluginObjects())
    finally:
        script.OmadaAPI = original_api


def test_collect_data_reports_failure_when_authentication_fails():
    """A genuine collection failure must be distinguishable from a successful empty scan."""
    plugin_objects, collected_ok = _run_collect_data({
        "auth": {"response_type": "error", "response_message": "bad credentials"},
        "sites": {"response_type": "success"},
        "active_sites": {},
        "devices": _EMPTY_API_RESULT,
        "clients": _EMPTY_API_RESULT,
    })

    assert collected_ok is False
    assert len(plugin_objects) == 0


def test_collect_data_reports_failure_when_site_population_fails():
    plugin_objects, collected_ok = _run_collect_data({
        "auth": {"response_type": "success"},
        "sites": {"response_type": "error", "response_message": "no accessible sites"},
        "active_sites": {},
        "devices": _EMPTY_API_RESULT,
        "clients": _EMPTY_API_RESULT,
    })

    assert collected_ok is False
    assert len(plugin_objects) == 0


def test_collect_data_succeeds_with_zero_entries_when_everything_is_offline():
    """Collection succeeding with zero devices/clients must NOT be reported as a failure -
    this is the case execute_plugin() needs to still request scan processing for."""
    plugin_objects, collected_ok = _run_collect_data({
        "auth": {"response_type": "success"},
        "sites": {"response_type": "success"},
        "active_sites": {"site-1": "Default"},
        "devices": _EMPTY_API_RESULT,
        "clients": _EMPTY_API_RESULT,
    })

    assert collected_ok is True


def test_collect_data_reports_failure_when_normalization_fails():
    """normalize_data() raising for one endpoint's batch (e.g. a malformed API response)
    must be reported as a genuine collection failure, not folded into "legitimately found
    nothing" - the devices endpoint's already-normalized objects must still be preserved,
    not discarded, since they were successfully collected before the clients failure."""
    plugin_objects, collected_ok = _run_collect_data({
        "auth": {"response_type": "success"},
        "sites": {"response_type": "success"},
        "active_sites": {"site-1": "Default"},
        "devices": {"response_type": "success", "response_result": {"result": {"data": [_CONNECTED_AP]}}},
        # A malformed entry (None has no .get()) makes normalize_data()'s internal
        # loop raise, which its own try/except catches and reports as an error.
        "clients": {"response_type": "success", "response_result": {"result": {"data": [None]}}},
    })

    assert collected_ok is False
    assert len(plugin_objects) == 1


def test_collect_data_reports_failure_when_devices_endpoint_call_fails():
    """get_devices() itself returning response_type="error" (e.g. an HTTP error, not a
    malformed-data normalize_data() failure) is a sibling failure mode to
    normalize_data() raising - both mean "we don't actually have this site's data" and
    must be reported as a genuine collection failure, not folded into "legitimately
    found nothing". The clients endpoint's already-collected object must still be
    preserved."""
    client = {"mac": "aa:bb:cc:dd:ee:03", "ip": "192.168.0.50", "name": "laptop", "deviceType": "pc", "status": 1, "lastSeen": 0}
    plugin_objects, collected_ok = _run_collect_data({
        "auth": {"response_type": "success"},
        "sites": {"response_type": "success"},
        "active_sites": {"site-1": "Default"},
        "devices": {"response_type": "error", "response_message": "HTTP 500"},
        "clients": {"response_type": "success", "response_result": {"result": {"data": [client]}}},
    })

    assert collected_ok is False
    assert len(plugin_objects) == 1


def test_collect_data_reports_failure_when_clients_endpoint_call_fails():
    """Same as the devices-endpoint-call-failure case above, for the clients endpoint."""
    plugin_objects, collected_ok = _run_collect_data({
        "auth": {"response_type": "success"},
        "sites": {"response_type": "success"},
        "active_sites": {"site-1": "Default"},
        "devices": {"response_type": "success", "response_result": {"result": {"data": [_CONNECTED_AP]}}},
        "clients": {"response_type": "error", "response_message": "HTTP 500"},
    })

    assert collected_ok is False
    assert len(plugin_objects) == 1
