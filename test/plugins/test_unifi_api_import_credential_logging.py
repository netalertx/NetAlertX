"""
Regression test: unifi_api_import.py's verbose siteDict log must never
contain the raw UNIFIAPI_api_key. The plugin decodes a site's config
(including the API key, in plaintext) and logged the whole decoded dict
via json.dumps() - at verbose log level, exposing a valid UniFi API key
in application logs/diagnostic bundles. Reported as a real vulnerability,
confirmed by reading the code, not a review comment to triage.

Run from inside the NetAlertX container, or locally - NetAlertX-specific
modules are stubbed out automatically before the script is imported.

    pytest test/plugins/test_unifi_api_import_credential_logging.py -v
"""

import os
import sys
import tempfile
import types
from unittest.mock import MagicMock

_tmp_log = tempfile.mkdtemp()

# Saves whatever was in sys.modules[name] before stubbing (None if nothing
# was there), restored in the finally block below - not skip-if-present.
# A skip-if-present guard treats "a genuinely installed real package" and
# "a leftover, possibly-incomplete stub another test file left behind"
# identically, silently reusing either one instead of this file's own
# intended stub - exactly how a different file's stub (missing a TIMEZONE
# case) once leaked into and broke this file's import in a full-suite run.
# Always replacing, then restoring in finally (so an exception during the
# import below still restores the prior state, not just the happy path),
# makes this file's behavior the same whether run standalone or as part of
# the full suite, regardless of what any other file left behind.
_stub_originals = {}


def _stub(name: str, **attrs):
    _stub_originals[name] = sys.modules.get(name)
    mod = types.ModuleType(name)
    for k, v in attrs.items():
        setattr(mod, k, v)
    sys.modules[name] = mod


_REAL_API_KEY = "sk-live-super-secret-unifi-key-12345"

_SITE_CONFIG = {
    "UNIFIAPI_site_name": "Example",
    "UNIFIAPI_base_url": "https://unifi.example.com/",
    "UNIFIAPI_api_version": "v1",
    "UNIFIAPI_api_key": _REAL_API_KEY,
    "UNIFIAPI_verify_ssl": True,
}

_mylog_calls = []


def _fake_mylog(level, args):
    _mylog_calls.append((level, args))


_stub("pytz", timezone=lambda tz: tz)
_stub("conf", tz=None)
_stub("const", logPath=_tmp_log)
_stub(
    "plugin_helper",
    Plugin_Objects=lambda *a, **k: MagicMock(),
    ScanFields=MagicMock,
    decode_settings_base64=lambda raw: dict(_SITE_CONFIG),
)
_stub("logger", mylog=_fake_mylog, Logger=MagicMock)
_stub(
    "helper",
    get_setting_value=lambda k: [object()] if k == "UNIFIAPI_sites" else ("UTC" if k == "TIMEZONE" else ""),
    hide_string=lambda s: s[0] + "*" * (len(s) - 2) + s[-1],
)
_stub("unifi_sm_api")
_stub("unifi_sm_api.api", SiteManagerAPI=lambda **k: MagicMock(get_sites=lambda: {"data": []}))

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


def test_verbose_log_never_contains_the_raw_api_key():
    """main() must not leak UNIFIAPI_api_key in plaintext through any
    mylog() call, at any log level - the real production risk (verbose
    logging enabled, siteDict logged wholesale)."""
    _mylog_calls.clear()
    unifi_api_import.main()

    for level, args in _mylog_calls:
        for arg in args:
            assert _REAL_API_KEY not in str(arg), (
                f"raw API key leaked in mylog('{level}', ...) call: {arg!r}"
            )


def test_verbose_log_still_contains_the_rest_of_the_site_config():
    """The fix must not go further than necessary - every other site_config
    field (useful for diagnosing a connection issue) must still appear in
    the verbose siteDict log line."""
    _mylog_calls.clear()
    unifi_api_import.main()

    sitedict_lines = [
        str(arg) for level, args in _mylog_calls if level == "verbose"
        for arg in args if "siteDict" in str(arg)
    ]
    assert len(sitedict_lines) == 1
    line = sitedict_lines[0]
    assert "Example" in line
    assert "https://unifi.example.com/" in line
    assert "v1" in line
