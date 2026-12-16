"""
Tests for avahi_scan/avahi_scan.py's resolve_mdns_name() timeout enforcement.

Run from inside the NetAlertX container (where the full environment is available),
or locally - in that case the NetAlertX-specific modules are stubbed out
automatically before the script is imported.

    pytest test/plugins/test_avahi_scan_timeout.py -v
"""

import os
import signal
import sys
import time
import tempfile
import types
from unittest.mock import MagicMock, patch

import pytest

# ---------------------------------------------------------------------------
# Stub NetAlertX-specific (and third-party) modules so tests can run outside
# the container. These stubs are only placeholders for the duration of the
# `import avahi_scan` below - they are popped from sys.modules again right
# after, so they don't leak into other test files sharing the same pytest
# session (which would otherwise shadow the real modules for every
# subsequent test).
# ---------------------------------------------------------------------------
_tmp_log = tempfile.mkdtemp()

# name -> whatever (real or previously-stubbed) module object was in
# sys.modules before this file's stub, or _MISSING if there was none - so it
# can be restored exactly afterward, not just deleted. A plain presence
# check ("only stub if absent") isn't enough here: pytz in particular may
# already be the REAL module by the time this file is collected (e.g. a
# different test file imported messaging.in_app first, which pulls in real
# pytz via utils.datetime_utils) - real pytz.timezone("") raises
# UnknownTimeZoneError, since this file's stubbed get_setting_value always
# returns "". This file's own stub must win regardless of import order.
_MISSING = object()
_previous_modules = {}


def _stub(name: str, **attrs):
    _previous_modules[name] = sys.modules.get(name, _MISSING)
    mod = types.ModuleType(name)
    for k, v in attrs.items():
        setattr(mod, k, v)
    sys.modules[name] = mod


_stub("zeroconf", Zeroconf=MagicMock)
_stub("pytz", timezone=lambda tz: tz)
_stub("conf", tz=None)
_stub("const", logPath=_tmp_log)
_stub("plugin_helper", Plugin_Objects=MagicMock, per_item_timeout=lambda run_timeout, count, floor=1: run_timeout)
_stub("logger", mylog=lambda *a: None, Logger=MagicMock)
_stub("helper", get_setting_value=lambda k, default="": "UTC" if k == "TIMEZONE" else "")
_stub("models")
_stub("models.device_instance", DeviceInstance=MagicMock)

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "server", "plugins", "avahi_scan"))

import avahi_scan  # noqa: E402

for _name, _previous in _previous_modules.items():
    if _previous is _MISSING:
        sys.modules.pop(_name, None)
    else:
        sys.modules[_name] = _previous


def test_resolve_mdns_name_does_not_hang_past_its_timeout():
    """socket.getnameinfo() talks directly to the libc resolver and ignores
    socket.setdefaulttimeout() - a single unreachable/slow host must not be
    allowed to block past the caller-supplied timeout, since the plugin
    runner's RUN_TIMEOUT kill-timeout is a shared budget across every device
    in one run (see config.json's "timeoutMultiplier"): one hanging lookup
    must not eat the time needed for the rest of the devices."""

    def hangs_forever(*args, **kwargs):
        time.sleep(30)
        return ("should-not-be-reached", "")

    with patch("avahi_scan.socket.getnameinfo", side_effect=hangs_forever):
        started = time.monotonic()
        result = avahi_scan.resolve_mdns_name("192.168.1.250", timeout=1)
        elapsed = time.monotonic() - started

    assert result == ""
    assert elapsed < 5, f"resolve_mdns_name() blocked for {elapsed:.1f}s past its 1s timeout"


@pytest.mark.skipif(not hasattr(signal, "pthread_sigmask"), reason="requires pthread_sigmask (POSIX)")
def test_resolve_mdns_name_bounded_when_resolver_ignores_signals():
    """A resolver stuck in a blocking C call (e.g. musl on Alpine) can't be
    interrupted by SIGALRM - the lookup must still be bounded by the
    per-device timeout. Blocking SIGALRM in the calling thread while the fake
    resolver sleeps reproduces that: a signal-based timeout only fires once
    the call returns on its own."""

    def uninterruptible(*args, **kwargs):
        signal.pthread_sigmask(signal.SIG_BLOCK, {signal.SIGALRM})
        try:
            time.sleep(4)
        finally:
            signal.pthread_sigmask(signal.SIG_UNBLOCK, {signal.SIGALRM})
        return ("should-not-be-reached", "")

    with patch("avahi_scan.socket.getnameinfo", side_effect=uninterruptible):
        started = time.monotonic()
        result = avahi_scan.resolve_mdns_name("192.168.1.251", timeout=1)
        elapsed = time.monotonic() - started

    assert result == ""
    assert elapsed < 3, f"resolve_mdns_name() blocked for {elapsed:.1f}s past its 1s timeout"


def test_resolve_mdns_name_returns_empty_on_lookup_error():
    """A resolver error (not a timeout) is logged and yields an empty name."""
    with patch("avahi_scan.socket.getnameinfo", side_effect=OSError("no PTR")):
        assert avahi_scan.resolve_mdns_name("192.168.1.11", timeout=2) == ""


def test_resolve_mdns_name_still_returns_a_fast_result():
    """Regression guard: the timeout enforcement must not break the normal,
    fast-resolving path."""
    with patch("avahi_scan.socket.getnameinfo", return_value=("myhost.local", "")):
        result = avahi_scan.resolve_mdns_name("192.168.1.10", timeout=5)

    assert result == "myhost.local"
