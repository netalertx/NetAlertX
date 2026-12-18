"""Tests for the SNMP discovery plugin (server/plugins/snmp_discovery/script.py).

Regression test: the primary "mib-2.3.1.1.2.15..." parsing branch built the MAC directly
from snmpwalk's raw (uppercase) hex dump without going through
normalize_mac(), unlike the plugin's other two parsing branches - so the
same device could be reported under two different MAC cases depending on
which SNMP output format matched that scan cycle, producing spurious
connect/disconnect events for what is really one device.

Run from inside the NetAlertX container, or locally - NetAlertX-specific
modules are stubbed out automatically before the script is imported.

    pytest "test/plugins/test_snmp_discovery.py" -v
"""

import importlib.util
import subprocess
import sys
import types
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest


def _load_snmp_discovery_module():
    missing_module = object()
    previous_modules = {}

    def stub(name, **attributes):
        previous_modules[name] = sys.modules.get(name, missing_module)
        module = types.ModuleType(name)
        for attribute, value in attributes.items():
            setattr(module, attribute, value)
        sys.modules[name] = module

    stub(
        "plugin_helper",
        Plugin_Objects=MagicMock,
        handleEmpty=lambda v: v if v not in (None, "") else "(unknown)",
        normalize_mac=lambda mac: mac.strip().lower().replace("-", ":"),
    )
    stub("logger", mylog=MagicMock(), Logger=MagicMock())
    stub("helper", get_setting_value=MagicMock(return_value=60))
    stub("const", logPath="/tmp")
    stub("conf", tz=None)
    stub("pytz", timezone=MagicMock(return_value="UTC"))

    module_path = Path(__file__).resolve().parents[2] / "server" / "plugins" / "snmp_discovery" / "script.py"
    spec = importlib.util.spec_from_file_location("snmp_discovery", module_path)
    module = importlib.util.module_from_spec(spec)
    try:
        spec.loader.exec_module(module)
    finally:
        for name, previous_module in previous_modules.items():
            if previous_module is missing_module:
                sys.modules.pop(name, None)
            else:
                sys.modules[name] = previous_module

    return module


snmp_discovery = _load_snmp_discovery_module()

ROUTER_CMD = "snmpwalk -v2c -c public -Oqn 192.168.1.14 .1.3.6.1.2.1.3.1.1.2"


def _run_main_with_output(output):
    """Run main() with subprocess.check_output faked to return `output`,
    and Plugin_Objects faked so add_object() calls can be inspected."""
    plugin_objects = MagicMock()

    with patch.object(snmp_discovery, "Plugin_Objects", return_value=plugin_objects), \
         patch("subprocess.check_output", return_value=output), \
         patch.object(sys, "argv", ["script.py", f"routers={ROUTER_CMD}"]):
        snmp_discovery.main()

    return plugin_objects


def test_numeric_oid_branch_normalizes_mac_case():
    """The branch that historically skipped normalize_mac() (GH #1775)."""
    output = 'mib-2.3.1.1.2.15.1.192.168.1.14 "2C F4 32 18 61 43 "\n'

    plugin_objects = _run_main_with_output(output)

    assert plugin_objects.add_object.call_count == 1
    call_kwargs = plugin_objects.add_object.call_args_list[0].kwargs
    assert call_kwargs["primaryId"] == "2c:f4:32:18:61:43"
    assert call_kwargs["foreignKey"] == "2c:f4:32:18:61:43"


def test_numeric_oid_branch_tolerates_repeated_whitespace_between_bytes():
    """Some snmpwalk output has runs of repeated spaces or embedded tabs
    between hex bytes rather than a single space. Splitting on a literal
    single space (the pre-fix behaviour) turns each extra space into an
    empty token, which normalize_mac() then zero-pads into a fabricated
    "00" octet, and leaves a tab glued to its neighboring byte instead of
    splitting it out - silently corrupting the MAC rather than just its
    case."""
    output = 'mib-2.3.1.1.2.15.1.192.168.1.14 "2C  F4\t32 18 61 43 "\n'

    plugin_objects = _run_main_with_output(output)

    assert plugin_objects.add_object.call_count == 1
    call_kwargs = plugin_objects.add_object.call_args_list[0].kwargs
    assert call_kwargs["primaryId"] == "2c:f4:32:18:61:43"
    assert call_kwargs["foreignKey"] == "2c:f4:32:18:61:43"


def test_total_failure_exits_and_does_not_overwrite_last_result():
    """When every router in the run times out, there's no trustworthy data
    at all - main() must exit non-zero (matching the framework's existing
    full-crash semantics) and must not call write_result_file(), since
    server/plugins/sync/sync.py forwards whatever's on disk to the hub with
    no awareness of this script's own exit code - overwriting a real
    previous result with an empty one would make the hub trust a false
    "found nothing" snapshot."""
    plugin_objects = MagicMock()

    with patch.object(snmp_discovery, "Plugin_Objects", return_value=plugin_objects), \
         patch("subprocess.check_output", side_effect=subprocess.TimeoutExpired(cmd=ROUTER_CMD, timeout=60)), \
         patch.object(sys, "argv", ["script.py", f"routers={ROUTER_CMD}"]):
        with pytest.raises(SystemExit) as exc_info:
            snmp_discovery.main()

    assert exc_info.value.code != 0
    plugin_objects.add_object.assert_not_called()
    plugin_objects.write_result_file.assert_not_called()


@pytest.mark.parametrize("fail_first", [True, False])
@pytest.mark.parametrize("good_output", [
    "",
    'mib-2.3.1.1.2.15.1.192.168.1.14 "2c f4 32 18 61 43 "\n',
])
def test_partial_failure_exits_and_preserves_last_result(fail_first, good_output):
    """A successful (even empty) walk cannot establish absence for a failed one."""
    plugin_objects = MagicMock()
    failure = subprocess.TimeoutExpired(cmd=ROUTER_CMD, timeout=60)
    results = [failure, good_output] if fail_first else [good_output, failure]

    with patch.object(snmp_discovery, "Plugin_Objects", return_value=plugin_objects), \
         patch("subprocess.check_output", side_effect=results), \
         patch.object(sys, "argv", ["script.py", f"routers={ROUTER_CMD},{ROUTER_CMD}"]):
        with pytest.raises(SystemExit) as exc_info:
            snmp_discovery.main()

    assert exc_info.value.code != 0
    assert plugin_objects.add_object.call_count == bool(good_output)
    plugin_objects.write_result_file.assert_not_called()


def test_complete_collection_with_empty_walk_publishes():
    plugin_objects = MagicMock()
    good_output = 'mib-2.3.1.1.2.15.1.192.168.1.14 "2c f4 32 18 61 43 "\n'

    with patch.object(snmp_discovery, "Plugin_Objects", return_value=plugin_objects), \
         patch("subprocess.check_output", side_effect=["", good_output]), \
         patch.object(sys, "argv", ["script.py", f"routers={ROUTER_CMD},{ROUTER_CMD}"]):
        snmp_discovery.main()

    plugin_objects.add_object.assert_called_once()
    plugin_objects.write_result_file.assert_called_once()


def test_all_three_output_formats_agree_on_mac_case():
    """The same physical MAC, reported through each of the plugin's three
    supported snmpwalk output formats, must normalize to the same devMac -
    otherwise NetAlertX's plugin-object diffing (idsHash in server/plugin.py)
    treats them as different devices and fires spurious connect/disconnect
    events for what is really one device."""
    outputs = [
        'mib-2.3.1.1.2.15.1.192.168.1.14 "2C F4 32 18 61 43 "\n',
        "IP-MIB::ipNetToMediaPhysAddress.17.192.168.1.14 = STRING: 2C:F4:32:18:61:43\n",
        "ipNetToMediaPhysAddress[3][192.168.1.14] 2C:F4:32:18:61:43\n",
    ]

    macs_seen = set()
    for output in outputs:
        plugin_objects = _run_main_with_output(output)
        assert plugin_objects.add_object.call_count == 1
        macs_seen.add(plugin_objects.add_object.call_args_list[0].kwargs["primaryId"])

    assert macs_seen == {"2c:f4:32:18:61:43"}
