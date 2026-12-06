"""
Tests for dig_scan/digscan.py and nslookup_scan/nslookup.py resolver output parsing.

    pytest test/plugins/test_dns_resolver_output.py -v
"""

import importlib.util
import sys
import types
from pathlib import Path
from unittest.mock import MagicMock, patch


def _is_dns_resolver_error(output):
    """Mirror the pure plugin_helper resolver-error predicate for isolated plugin imports."""
    if not output:
        return False
    output_lower = str(output).lower()
    return any(
        marker in output_lower
        for marker in (
            "communications error",
            "connection refused",
            "no servers could be reached",
            "no response from server",
            "timed out",
        )
    )


def _load_plugin_module(module_name, script_path):
    """Import a plugin script with temporary dependency stubs, then restore sys.modules."""
    missing_module = object()
    previous_modules = {}

    def stub(name, **attributes):
        previous_modules[name] = sys.modules.get(name, missing_module)
        module = types.ModuleType(name)
        for attribute, value in attributes.items():
            setattr(module, attribute, value)
        sys.modules[name] = module

    stub("pytz", timezone=lambda tz: tz)
    stub("conf", tz=None)
    stub("const", logPath="/tmp")
    stub("plugin_helper", Plugin_Objects=MagicMock, is_dns_resolver_error=_is_dns_resolver_error)
    stub("logger", mylog=lambda *a: None, Logger=MagicMock)
    stub("helper", get_setting_value=lambda key: "UTC")
    stub("models")
    stub("models.device_instance", DeviceInstance=MagicMock)

    spec = importlib.util.spec_from_file_location(module_name, script_path)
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


_plugins_root = Path(__file__).resolve().parents[2] / "server" / "plugins"
digscan = _load_plugin_module("digscan", _plugins_root / "dig_scan" / "digscan.py")
nslookup = _load_plugin_module("nslookup", _plugins_root / "nslookup_scan" / "nslookup.py")

IP = "192.168.10.10"


def _run_main_with_lookup(module, lookup_function_name, lookup_result):
    """Run a resolver plugin's main function with one mocked device lookup."""
    devices = [{"devMac": "aa:bb:cc:dd:ee:ff", "devLastIP": IP}]
    writes = []
    device_handler = types.SimpleNamespace(
        getAll=lambda: devices,
        getUnknown=lambda: devices,
    )

    class FakePluginObjects:
        def __init__(self, result_file):
            self.objects = []

        def add_object(self, **kwargs):
            self.objects.append(kwargs)

        def write_result_file(self):
            writes.append(self.objects)

    def setting_value(key):
        if key.endswith("_RUN_TIMEOUT"):
            return 10
        return False

    with (
        patch.object(module, "DeviceInstance", return_value=device_handler),
        patch.object(module, "get_setting_value", side_effect=setting_value),
        patch.object(module, "Plugin_Objects", FakePluginObjects),
        patch.object(module, lookup_function_name, return_value=lookup_result),
    ):
        result = module.main()

    return result, writes


def test_dig_resolver_failure_skips_result_file_and_returns_error():
    result, writes = _run_main_with_lookup(digscan, "execute_name_lookup", ("", "", True))

    assert result == 1
    assert writes == []


def test_nslookup_resolver_failure_skips_result_file_and_returns_error():
    result, writes = _run_main_with_lookup(nslookup, "execute_nslookup", ("", "", True))

    assert result == 1
    assert writes == []


def test_dig_negative_answer_still_writes_an_empty_successful_result():
    result, writes = _run_main_with_lookup(digscan, "execute_name_lookup", ("", "", False))

    assert result == 0
    assert writes == [[]]


def test_nslookup_negative_answer_still_writes_an_empty_successful_result():
    result, writes = _run_main_with_lookup(nslookup, "execute_nslookup", ("", "", False))

    assert result == 0
    assert writes == [[]]


def _completed_process(stdout="", stderr="", returncode=0):
    """Build a completed subprocess result for resolver command tests."""
    return types.SimpleNamespace(stdout=stdout, stderr=stderr, returncode=returncode)


def _dig_lookup(output, stderr="", returncode=0):
    """Run digscan's lookup with dig output mocked."""
    process_result = _completed_process(output, stderr, returncode)
    with patch.object(digscan.subprocess, "run", return_value=process_result) as mock_run:
        result = digscan.execute_name_lookup(IP, 10)
    return result, mock_run


def _nslookup_lookup(output, stderr="", returncode=0):
    """Run nslookup's lookup with nslookup output mocked."""
    process_result = _completed_process(output, stderr, returncode)
    with patch.object(nslookup.subprocess, "run", return_value=process_result) as mock_run:
        result = nslookup.execute_nslookup(IP, 10)
    return result, mock_run


def test_dig_resolver_error_before_ptr_answer_is_not_part_of_the_name():
    output = ";; communications error to 192.168.10.203#53: timed out\nhost.example.\n"

    result, _ = _dig_lookup(output)

    assert result == ("host.example.", "", False)


def test_dig_resolver_error_without_answer_returns_empty_name():
    output = (
        ";; communications error to 192.168.10.203#53: timed out\n"
        ";; no servers could be reached\n"
    )

    result, _ = _dig_lookup(output)

    assert result == ("", "", True)


def test_dig_multiple_ptr_answers_do_not_create_a_multiline_value():
    result, _ = _dig_lookup("first.example.\nsecond.example.\n")

    assert result == ("first.example.", "", False)
    assert "\n" not in result[0]


def test_dig_stderr_is_not_merged_into_parsed_stdout():
    _, mock_run = _dig_lookup("host.example.\n")

    assert mock_run.call_args.kwargs["capture_output"] is True


def test_nslookup_stderr_is_not_merged_into_parsed_stdout():
    _, mock_run = _nslookup_lookup(
        "Server: 192.168.10.203\nAddress: 192.168.10.203#53\n\n10.10.168.192.in-addr.arpa name = host.example.\n"
    )

    assert mock_run.call_args.kwargs["capture_output"] is True


def test_nslookup_successful_output_still_parses_name_and_server():
    result, _ = _nslookup_lookup(
        "Server: 192.168.10.203\nAddress: 192.168.10.203#53\n\n10.10.168.192.in-addr.arpa name = host.example.\n"
    )

    assert result == ("host.example.", "192.168.10.203", False)


def test_nslookup_resolver_error_without_answer_returns_empty_name():
    output = (
        ";; communications error to 192.168.10.203#53: timed out\n"
        ";; no servers could be reached\n"
    )

    result, _ = _nslookup_lookup(output)

    assert result == ("", "", True)


def test_dig_stderr_only_resolver_error_marks_resolver_failure():
    result, _ = _dig_lookup(
        "",
        stderr=";; communications error to 192.168.10.203#53: connection refused\n",
        returncode=9,
    )

    assert result == ("", "", True)


def test_nslookup_stderr_only_timeout_marks_resolver_failure():
    result, _ = _nslookup_lookup(
        "",
        stderr="*** Can't find server name for address 192.168.10.203: Timed out\n",
        returncode=1,
    )

    assert result == ("", "", True)


def test_nslookup_nxdomain_is_a_negative_answer_not_a_resolver_failure():
    result, _ = _nslookup_lookup(
        "** server can't find 10.10.168.192.in-addr.arpa: NXDOMAIN\n",
        returncode=1,
    )

    assert result == ("", "", False)


def test_dig_empty_successful_response_is_not_a_resolver_failure():
    result, _ = _dig_lookup("", returncode=0)

    assert result == ("", "", False)


def test_dig_timeout_marks_resolver_failure():
    with patch.object(
        digscan.subprocess,
        "run",
        side_effect=digscan.subprocess.TimeoutExpired(["dig"], 10),
    ):
        result = digscan.execute_name_lookup(IP, 10)

    assert result == ("", "", True)
