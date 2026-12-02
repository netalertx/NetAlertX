"""
Tests for dig_scan/digscan.py and nslookup_scan/nslookup.py resolver output parsing.

    pytest test/plugins/test_dns_resolver_output.py -v
"""

import os
import sys
import tempfile
import types
from unittest.mock import MagicMock, patch

_tmp_log = tempfile.mkdtemp()

_stubbed_module_names = []


def _stub(name: str, **attrs):
    """Register a placeholder module in sys.modules if the real one is absent."""
    if name not in sys.modules:
        mod = types.ModuleType(name)
        for k, v in attrs.items():
            setattr(mod, k, v)
        sys.modules[name] = mod
        _stubbed_module_names.append(name)


_stub("pytz", timezone=lambda tz: tz)
_stub("conf", tz=None)
_stub("const", logPath=_tmp_log)
_stub("plugin_helper", Plugin_Objects=MagicMock)
_stub("logger", mylog=lambda *a: None, Logger=MagicMock)
_stub("helper", get_setting_value=lambda k, default="": "")
_stub("models")
_stub("models.device_instance", DeviceInstance=MagicMock)

_test_root = os.path.join(os.path.dirname(__file__), "..", "..", "server", "plugins")
sys.path.insert(0, os.path.join(_test_root, "dig_scan"))
sys.path.insert(0, os.path.join(_test_root, "nslookup_scan"))

import digscan  # noqa: E402
import nslookup  # noqa: E402

for _name in _stubbed_module_names:
    sys.modules.pop(_name, None)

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
