"""
Tests for dig_scan/digscan.py and nslookup_scan/nslookup.py resolver output parsing.

    pytest test/plugins/test_dns_resolver_output.py -v
"""

import importlib.util
import sys
import types
from pathlib import Path
from unittest.mock import MagicMock, patch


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
    stub("plugin_helper", Plugin_Objects=MagicMock)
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


def _dig_lookup(output):
    """Run digscan's lookup with dig output mocked."""
    with patch.object(digscan.subprocess, "check_output", return_value=output) as mock_check_output:
        result = digscan.execute_name_lookup(IP, 10)
    return result, mock_check_output


def _nslookup_lookup(output):
    """Run nslookup's lookup with nslookup output mocked."""
    with patch.object(nslookup.subprocess, "check_output", return_value=output) as mock_check_output:
        result = nslookup.execute_nslookup(IP, 10)
    return result, mock_check_output


def test_dig_resolver_error_before_ptr_answer_is_not_part_of_the_name():
    output = ";; communications error to 192.168.10.203#53: timed out\nhost.example.\n"

    result, _ = _dig_lookup(output)

    assert result == ("host.example.", "")


def test_dig_resolver_error_without_answer_returns_empty_name():
    output = (
        ";; communications error to 192.168.10.203#53: timed out\n"
        ";; no servers could be reached\n"
    )

    result, _ = _dig_lookup(output)

    assert result == ("", "")


def test_dig_multiple_ptr_answers_do_not_create_a_multiline_value():
    result, _ = _dig_lookup("first.example.\nsecond.example.\n")

    assert result == ("first.example.", "")
    assert "\n" not in result[0]


def test_dig_stderr_is_not_merged_into_parsed_stdout():
    _, mock_check_output = _dig_lookup("host.example.\n")

    assert mock_check_output.call_args.kwargs["stderr"] == digscan.subprocess.PIPE


def test_nslookup_stderr_is_not_merged_into_parsed_stdout():
    _, mock_check_output = _nslookup_lookup(
        "Server: 192.168.10.203\nAddress: 192.168.10.203#53\n\n10.10.168.192.in-addr.arpa name = host.example.\n"
    )

    assert mock_check_output.call_args.kwargs["stderr"] == nslookup.subprocess.PIPE


def test_nslookup_successful_output_still_parses_name_and_server():
    result, _ = _nslookup_lookup(
        "Server: 192.168.10.203\nAddress: 192.168.10.203#53\n\n10.10.168.192.in-addr.arpa name = host.example.\n"
    )

    assert result == ("host.example.", "192.168.10.203")


def test_nslookup_resolver_error_without_answer_returns_empty_name():
    output = (
        ";; communications error to 192.168.10.203#53: timed out\n"
        ";; no servers could be reached\n"
    )

    result, _ = _nslookup_lookup(output)

    assert result == ("", "")
