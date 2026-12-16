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

import pytest

_tmp_log = tempfile.mkdtemp()

_MISSING = object()
_previous_modules = {}


def _stub(name: str, **attrs):
    """Replace sys.modules[name] with a bare module carrying the given attributes,
    recording whatever was there before (a real module, or _MISSING) so it can be
    restored exactly afterward instead of just deleted."""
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
_stub("helper", get_setting_value=lambda k, default="": "UTC" if k == "TIMEZONE" else "")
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


def test_execute_scan_reports_partial_failure_but_keeps_successful_devices():
    """A per-interface timeout must not be indistinguishable from "scanned fine,
    found nothing" - execute_scan() must report any_failed=True even when other
    interfaces succeeded, but all_failed must stay False since real, trustworthy
    data exists from the interfaces that did work. Dropping ALL of this run's
    data (not just the failed interface's) when only part of it failed would be
    a worse outcome than today's per-interface failure, not a safer one."""
    calls = {"n": 0}

    def fake_check_output(*args, **kwargs):
        """Time out on the first call, succeed on every call after that."""
        calls["n"] += 1
        if calls["n"] == 1:
            raise subprocess.TimeoutExpired(cmd="nmap", timeout=5)
        return "<xml><host/></xml>"

    with patch("nmap_dev.subprocess.check_output", side_effect=fake_check_output), \
         patch("nmap_dev.parse_nmap_xml", return_value=[{"ip": "1.2.3.4", "mac": "aa:bb:cc:dd:ee:ff", "name": "", "vendor": "", "interface": ""}]):
        devices, any_failed, all_failed = nmap_dev.execute_scan(
            ["--interface=eth0", "--interface=eth1"], 5, False, "nmap --privileged -sn"
        )

    assert any_failed is True
    assert all_failed is False
    assert len(devices) == 1  # the successful interface's device is still kept


def test_execute_scan_reports_no_failure_when_everything_succeeds():
    """Regression guard: a clean run across every interface must not be
    flagged as failed."""
    with patch("nmap_dev.subprocess.check_output", return_value="<xml><host/></xml>"), \
         patch("nmap_dev.parse_nmap_xml", return_value=[]):
        devices, any_failed, all_failed = nmap_dev.execute_scan(["--interface=eth0"], 5, False, "nmap --privileged -sn")

    assert any_failed is False
    assert all_failed is False
    assert devices == []


def test_execute_scan_reports_total_failure_when_every_interface_fails():
    """When nothing succeeded at all, all_failed must be True - this is the
    one case with zero trustworthy information, matching the framework's
    existing full-crash semantics (a totally failed script already gets its
    local rows excluded by subprocess_ok)."""
    with patch("nmap_dev.subprocess.check_output", side_effect=subprocess.TimeoutExpired(cmd="nmap", timeout=5)):
        devices, any_failed, all_failed = nmap_dev.execute_scan(
            ["--interface=eth0", "--interface=eth1"], 5, False, "nmap --privileged -sn"
        )

    assert any_failed is True
    assert all_failed is True
    assert devices == []


def test_main_writes_result_on_partial_failure_but_does_not_exit():
    """A partial failure must still persist the real data from the interfaces
    that succeeded, and must not exit non-zero - exiting here would make the
    core runner discard that real data too, via subprocess_ok, which is a
    worse outcome than today's per-interface failure handling."""
    plugin_objects = MagicMock()
    with patch.object(nmap_dev, "Plugin_Objects", return_value=plugin_objects), \
         patch.object(nmap_dev, "get_setting_value", return_value=""), \
         patch.object(nmap_dev, "execute_scan", return_value=([], True, False)):
        nmap_dev.main()

    plugin_objects.write_result_file.assert_called_once()


def test_main_skips_write_and_exits_on_total_failure():
    """When every interface failed, main() must not overwrite the last
    known-good result file (server/plugins/sync/sync.py forwards whatever is
    on disk to the hub with no awareness of this script's own exit code) and
    must exit non-zero so the core runner's subprocess_ok tracking excludes
    this cycle locally too."""
    plugin_objects = MagicMock()
    with patch.object(nmap_dev, "Plugin_Objects", return_value=plugin_objects), \
         patch.object(nmap_dev, "get_setting_value", return_value=""), \
         patch.object(nmap_dev, "execute_scan", return_value=([], True, True)):
        with pytest.raises(SystemExit) as exc_info:
            nmap_dev.main()

    assert exc_info.value.code != 0
    plugin_objects.write_result_file.assert_not_called()


def test_main_writes_result_and_does_not_exit_on_full_success():
    """Regression guard: a clean run must still persist its results and
    return normally."""
    plugin_objects = MagicMock()
    with patch.object(nmap_dev, "Plugin_Objects", return_value=plugin_objects), \
         patch.object(nmap_dev, "get_setting_value", return_value=""), \
         patch.object(nmap_dev, "execute_scan", return_value=([], False, False)):
        nmap_dev.main()

    plugin_objects.write_result_file.assert_called_once()
