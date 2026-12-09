"""
Tests for nmap_dev_scan/nmap_dev.py's execute_scan_on_interface() timeout
handling.

Run from inside the NetAlertX container (where the full environment is available),
or locally - in that case the NetAlertX-specific modules are stubbed out
automatically before the script is imported.

    pytest test/plugins/test_nmap_dev_timeout.py -v
"""

import os
import sys
import subprocess
import tempfile
import types
from unittest.mock import MagicMock, patch

_tmp_log = tempfile.mkdtemp()

_MISSING = object()
_previous_modules = {}


def _stub(name: str, **attrs):
    _previous_modules[name] = sys.modules.get(name, _MISSING)
    mod = types.ModuleType(name)
    for k, v in attrs.items():
        setattr(mod, k, v)
    sys.modules[name] = mod


_stub("nmap", PortScanner=MagicMock)
_stub("pytz", timezone=lambda tz: tz)
_stub("conf", tz=None)
_stub("const", logPath=_tmp_log)
_stub("plugin_helper", Plugin_Objects=MagicMock)
_stub("logger", mylog=lambda *a: None, Logger=MagicMock)
_stub("helper", get_setting_value=lambda k, default="": "")
_stub("utils")
_stub("utils.crypto_utils", string_to_fake_mac=lambda v: "fa:ce:00:00:00:00")

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "server", "plugins", "nmap_dev_scan"))

import nmap_dev  # noqa: E402

for _name, _previous in _previous_modules.items():
    if _previous is _MISSING:
        sys.modules.pop(_name, None)
    else:
        sys.modules[_name] = _previous


def test_execute_scan_on_interface_survives_timeout():
    """A scan that exceeds its timeout must return empty output and log,
    not crash the whole script with an uncaught TimeoutExpired - matching
    the sibling nmap_scan plugin's existing handling of the same error."""
    with patch(
        "nmap_dev.subprocess.check_output",
        side_effect=subprocess.TimeoutExpired(cmd="nmap", timeout=5),
    ):
        result = nmap_dev.execute_scan_on_interface("--interface=eth0", 5, "nmap --privileged -sn")

    assert result == ""


def test_execute_scan_on_interface_still_returns_output_on_success():
    """Regression guard: the timeout handling must not break the normal path."""
    with patch("nmap_dev.subprocess.check_output", return_value="<xml>ok</xml>"):
        result = nmap_dev.execute_scan_on_interface("--interface=eth0", 5, "nmap --privileged -sn")

    assert result == "<xml>ok</xml>"
