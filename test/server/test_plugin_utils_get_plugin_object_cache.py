"""
Regression tests for getPluginObject() (server/utils/plugin_utils.py):
- the per-call file re-read, and
- the per-call full-table linear scan.

getPluginObject() opened and json.load()'d apiPath + "table_plugins_objects.json"
from scratch on every single call, then linearly scanned every row in it.
That file is an unfiltered dump of the entire Plugins_Objects table (every
plugin's rows, not just the caller's) - on a real instance with 200k+ rows
across all plugins, and a caller like mqtt.py's create_sensor() invoking
this 8 times per device, this turned into ~3s of file I/O + JSON parsing
per call, confirmed against a live production app.log (116 devices x 8
calls each, ~3s apart, every single call - not just ones involving an
actual MQTT publish). The file never changes within one plugin subprocess's
lifetime (it's only rewritten by the separate main-loop process's
update_api()), so caching the parsed contents after the first call for the
rest of that process's life is safe and requires no invalidation.

Caching the raw file fixed the I/O, but every call still scanned all 200k+
rows looking for the caller's own plugin's rows mixed in with everyone
else's. `plugin` is now a required, explicit parameter (not just another
key inside the keyValues dict) so the cache can group rows by plugin at
load time and each call only scans its own plugin's (much smaller) bucket -
and so a future caller can't silently omit it and fall back to scanning
every other plugin's rows too, which is the exact cost this was added to
eliminate.

Run from inside the NetAlertX container, or locally with NETALERTX_DATA/
NETALERTX_CONFIG pointing at a fake config dir (see test/server/ sibling
tests for the pattern) - this does not need the full plugin.py/api.py
dependency chain (graphene/pydantic), only conf/helper/const/logger.

    pytest test/server/test_plugin_utils_get_plugin_object_cache.py -v
"""

import json
import os
import sys
import tempfile
import shutil
from unittest.mock import mock_open, patch

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "server"))

import utils.plugin_utils as plugin_utils  # noqa: E402

FILE_CONTENTS = json.dumps({
    "data": [
        {"plugin": "MQTT", "watchedValue3": "hash-a", "watchedValue1": "Device A"},
        {"plugin": "MQTT", "watchedValue3": "hash-b", "watchedValue1": "Device B"},
        {"plugin": "WEBHOOK", "watchedValue3": "hash-a", "watchedValue1": "Unrelated plugin, same hash"},
    ]
})


def setup_function():
    """Each test starts with a clean cache - getPluginObject() caches
    module-globally, which would otherwise leak state between tests."""
    plugin_utils._plugin_objects_cache.clear()


def test_repeated_calls_only_read_the_file_once():
    with patch("builtins.open", mock_open(read_data=FILE_CONTENTS)) as mock_file:
        plugin_utils.getPluginObject("MQTT", {"watchedValue3": "hash-a"})
        plugin_utils.getPluginObject("MQTT", {"watchedValue3": "hash-b"})
        plugin_utils.getPluginObject("MQTT", {"watchedValue3": "hash-does-not-exist"})

    assert mock_file.call_count == 1


def test_cached_lookups_still_return_correct_results():
    with patch("builtins.open", mock_open(read_data=FILE_CONTENTS)):
        first = plugin_utils.getPluginObject("MQTT", {"watchedValue3": "hash-a"})
        second = plugin_utils.getPluginObject("MQTT", {"watchedValue3": "hash-b"})
        missing = plugin_utils.getPluginObject("MQTT", {"watchedValue3": "hash-does-not-exist"})

    assert first["watchedValue1"] == "Device A"
    assert second["watchedValue1"] == "Device B"
    assert missing == {}


def test_lookup_is_scoped_to_the_requested_plugin_only():
    """Two different plugins can share the same value for every other
    key (e.g. the same hash) without colliding - the plugin argument must
    actually scope the match, not just happen to work because the first
    matching row in file order belongs to the right plugin."""
    with patch("builtins.open", mock_open(read_data=FILE_CONTENTS)):
        mqtt_result = plugin_utils.getPluginObject("MQTT", {"watchedValue3": "hash-a"})
        webhook_result = plugin_utils.getPluginObject("WEBHOOK", {"watchedValue3": "hash-a"})

    assert mqtt_result["watchedValue1"] == "Device A"
    assert webhook_result["watchedValue1"] == "Unrelated plugin, same hash"


def test_unknown_plugin_returns_empty_without_raising():
    with patch("builtins.open", mock_open(read_data=FILE_CONTENTS)):
        result = plugin_utils.getPluginObject("SOME_PLUGIN_WITH_NO_ROWS", {"watchedValue3": "hash-a"})

    assert result == {}


def test_failed_read_is_retried_on_the_next_call_once_the_file_recovers():
    """A failed read (file missing, or - the real production race this
    cache has to tolerate - caught mid-write by write_file()'s non-atomic
    truncate-then-write, producing invalid JSON) must NOT be cached as
    permanently empty. Unlike a successful parse, which is safe to cache
    for the rest of this process's life (the file is only ever rewritten by
    a separate process), a failure here could be purely transient - caching
    it would make every subsequent lookup in this same run wrongly report
    every row as not-found until the process restarts."""
    objects_open = mock_open(read_data=FILE_CONTENTS)
    other_open = mock_open()
    objects_open_calls = []

    def fake_open(path, *args, **kwargs):
        """Fail the first open of the objects file, succeed afterwards. Any
        other path (e.g. the logger's background writer thread flushing
        app.log while builtins.open is patched process-wide) gets its own
        throwaway handle so it can't consume this test's failure sequence."""
        if str(path).endswith("table_plugins_objects.json"):
            objects_open_calls.append(path)
            if len(objects_open_calls) == 1:
                raise FileNotFoundError()
            return objects_open(path, *args, **kwargs)
        return other_open(path, *args, **kwargs)

    with patch("builtins.open", fake_open):
        first = plugin_utils.getPluginObject("MQTT", {"watchedValue3": "hash-a"})
        second = plugin_utils.getPluginObject("MQTT", {"watchedValue3": "hash-a"})

    assert first == {}
    assert second["watchedValue1"] == "Device A"
    assert len(objects_open_calls) == 2


def test_file_content_change_invalidates_the_cache():
    """The one real caller (mqtt.py's create_sensor(), 8x per device) runs
    in its own subprocess while table_plugins_objects.json is rewritten by
    the separate main-loop process's update_api() - a long enough run can
    genuinely overlap a rewrite. A cache keyed only on "have we read this
    path before" (no mtime check) would keep serving the pre-rewrite rows
    for the rest of that subprocess's life. Uses a real file (not mock_open)
    since this exercises os.path.getmtime(), not just open()."""
    tmpdir = tempfile.mkdtemp()
    try:
        path = os.path.join(tmpdir, "table_plugins_objects.json")
        with open(path, "w") as f:
            f.write(FILE_CONTENTS)
        os.utime(path, (1000000000, 1000000000))

        with patch.object(plugin_utils, "apiPath", tmpdir + os.sep):
            first = plugin_utils.getPluginObject("MQTT", {"watchedValue3": "hash-a"})

            new_contents = json.dumps({
                "data": [{"plugin": "MQTT", "watchedValue3": "hash-a", "watchedValue1": "Updated Device A"}]
            })
            with open(path, "w") as f:
                f.write(new_contents)
            os.utime(path, (1000000100, 1000000100))

            second = plugin_utils.getPluginObject("MQTT", {"watchedValue3": "hash-a"})
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)

    assert first["watchedValue1"] == "Device A"
    assert second["watchedValue1"] == "Updated Device A"


def test_unchanged_file_is_served_from_cache_without_reopening():
    """The mtime check itself must not defeat the whole point of caching -
    a second call with no file change must not reopen/reparse the file."""
    tmpdir = tempfile.mkdtemp()
    try:
        path = os.path.join(tmpdir, "table_plugins_objects.json")
        with open(path, "w") as f:
            f.write(FILE_CONTENTS)
        os.utime(path, (1000000000, 1000000000))

        with patch.object(plugin_utils, "apiPath", tmpdir + os.sep):
            plugin_utils.getPluginObject("MQTT", {"watchedValue3": "hash-a"})

            with patch("builtins.open", side_effect=AssertionError("must not reopen when mtime is unchanged")):
                second = plugin_utils.getPluginObject("MQTT", {"watchedValue3": "hash-a"})
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)

    assert second["watchedValue1"] == "Device A"


def test_different_file_paths_are_cached_independently():
    """Guard against a cache keyed too broadly - a different apiPath value
    (e.g. a different deployment) must not reuse another path's cached data."""
    with patch.object(plugin_utils, "apiPath", "/fake/path/one/"), \
            patch("builtins.open", mock_open(read_data=FILE_CONTENTS)):
        plugin_utils.getPluginObject("MQTT", {"watchedValue3": "hash-a"})

    other_contents = json.dumps({"data": [{"plugin": "MQTT", "watchedValue3": "hash-a", "watchedValue1": "Different Device"}]})
    with patch.object(plugin_utils, "apiPath", "/fake/path/two/"), \
            patch("builtins.open", mock_open(read_data=other_contents)) as mock_file_two:
        result = plugin_utils.getPluginObject("MQTT", {"watchedValue3": "hash-a"})

    assert mock_file_two.call_count == 1
    assert result["watchedValue1"] == "Different Device"
