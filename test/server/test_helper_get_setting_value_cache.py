"""
Regression test for get_setting_value()'s SETTINGS_SECONDARYCACHE (server/helper.py):

SETTINGS_SECONDARYCACHE is checked and returned before conf.mySettings is
ever consulted, and nothing clears it as a result of conf.mySettings being
replaced - only get_setting()'s own table_settings.json-mtime check clears
it, and only as a side effect of a *different* key missing from
conf.mySettings entirely. importConfigs() rebuilds conf.mySettings on every
main-loop iteration specifically so settings changes apply without a
restart (server/__main__.py) - but once a key is resolved once via
get_setting_value(), it stayed cached for the rest of that process's
uptime regardless of later reloads. use_cache=False lets a caller that
needs to see a live reload (e.g. app_state.py's CHECK_VERSION read) opt
out of the stale read without changing behavior for any other caller.

    pytest test/server/test_helper_get_setting_value_cache.py -v
"""

import os
import sys
from unittest.mock import patch

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "server"))

import helper  # noqa: E402
import conf  # noqa: E402

_BOOLEAN_TYPE = '{"dataType": "boolean","elements": [{"elementType": "input","elementOptions": [{ "type": "checkbox" }],"transformers": []}]}'


def setup_function():
    helper.SETTINGS_SECONDARYCACHE.clear()


def test_stale_secondarycache_entry_is_returned_by_default():
    """Baseline: today's documented behavior for every other caller - once
    cached, a key is never re-resolved from conf.mySettings again."""
    helper.SETTINGS_SECONDARYCACHE["CHECK_VERSION"] = False

    with patch.object(
        conf, "mySettings", [("CHECK_VERSION", "name", "general", _BOOLEAN_TYPE, "desc", "True")]
    ):
        assert helper.get_setting_value("CHECK_VERSION", True) is False


def test_use_cache_false_bypasses_a_stale_secondarycache_entry():
    """The opt-out: a stale cached value must not shadow a reloaded
    conf.mySettings value when the caller explicitly asks to skip it."""
    helper.SETTINGS_SECONDARYCACHE["CHECK_VERSION"] = False

    with patch.object(
        conf, "mySettings", [("CHECK_VERSION", "name", "general", _BOOLEAN_TYPE, "desc", "True")]
    ):
        assert helper.get_setting_value("CHECK_VERSION", True, use_cache=False) is True


def test_use_cache_false_still_populates_the_cache_for_other_callers():
    """Opting out of *reading* the cache shouldn't stop it from being kept
    up to date for callers that do use it."""
    helper.SETTINGS_SECONDARYCACHE.pop("CHECK_VERSION", None)

    with patch.object(
        conf, "mySettings", [("CHECK_VERSION", "name", "general", _BOOLEAN_TYPE, "desc", "True")]
    ):
        helper.get_setting_value("CHECK_VERSION", True, use_cache=False)

    assert helper.SETTINGS_SECONDARYCACHE["CHECK_VERSION"] is True
