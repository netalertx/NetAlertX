"""
Regression guard for the CHECK_VERSION setting (GitHub issue #1918):
server/app_state.py must not call checkNewVersion() - which makes an
outbound GitHub API request - when the user has disabled automatic
version checks, either on first init or on the hourly re-check path.
"""

import os
import sys
import tempfile
import shutil
import json
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "server"))

import app_state  # noqa: E402
import conf  # noqa: E402
import helper  # noqa: E402


class TestAppStateCheckVersionSetting(unittest.TestCase):
    def setUp(self):
        self._tmpdir = tempfile.mkdtemp()
        self._patchers = [
            patch("app_state.apiPath", self._tmpdir + os.sep),
            patch("app_state.broadcast_state_update"),
        ]
        for p in self._patchers:
            p.start()

    def tearDown(self):
        for p in self._patchers:
            p.stop()
        shutil.rmtree(self._tmpdir, ignore_errors=True)

    def test_check_new_version_not_called_on_first_init_when_disabled(self):
        """First-time init (no app_state.json yet) must skip the outbound
        checkNewVersion() call entirely when CHECK_VERSION is False."""
        with patch("app_state.get_setting_value", return_value=False), \
                patch("app_state.checkNewVersion") as mock_check:
            state = app_state.updateState()

        mock_check.assert_not_called()
        self.assertFalse(state.isNewVersion)
        self.assertFalse(state.checkVersionEnabled)

    def test_check_new_version_called_on_first_init_when_enabled(self):
        """Backward-compat: with CHECK_VERSION left at its default True,
        first-time init still calls checkNewVersion() exactly as before."""
        with patch("app_state.get_setting_value", return_value=True), \
                patch("app_state.checkNewVersion", return_value=False) as mock_check:
            state = app_state.updateState()

        mock_check.assert_called_once()
        self.assertTrue(state.checkVersionEnabled)

    def test_hourly_recheck_skipped_when_disabled(self):
        """The hourly re-check (gated on isNewVersionChecked age) must not
        fire when CHECK_VERSION is disabled, even once the hour has
        elapsed and a previous state file already exists."""
        with patch("app_state.get_setting_value", return_value=False), \
                patch("app_state.checkNewVersion") as mock_check:
            # First call creates app_state.json with an old isNewVersionChecked.
            app_state.updateState()
            # Manually age the persisted state past the hourly threshold.
            state_file = os.path.join(self._tmpdir, "app_state.json")
            with open(state_file, "r") as f:
                data = json.load(f)
            data["isNewVersionChecked"] = 0
            with open(state_file, "w") as f:
                json.dump(data, f)

            app_state.updateState()

        mock_check.assert_not_called()

    def test_check_is_deferred_on_a_fresh_install_before_settings_exist(self):
        """Real bug, caught in review, then corrected again after live
        upgrade testing found the fix itself was still wrong: app_state_class
        is first constructed (server/__main__.py's "Initializing"
        updateState() call) before initialise.py's importConfigs() has ever
        run, so on a genuinely fresh install - or the first start after
        upgrading to a version that just introduced CHECK_VERSION - neither
        conf.mySettings nor table_settings.json have the key yet.

        An earlier version of this test asserted checkNewVersion() SHOULD
        fire eagerly in this exact window, defaulting to enabled - that
        was itself the bug a real user hit: they had already written
        CHECK_VERSION=False into app.conf before the upgrade's first start,
        but this exact race meant get_setting_value() couldn't see it yet
        and silently fell back to the hardcoded True default, firing one
        unwanted outbound GitHub request before their real setting was
        ever read. The correct behavior is to defer the decision instead
        of guessing - isNewVersionChecked=0 means the existing hourly-
        recheck block (not this branch) fires the real first check on the
        very next updateState() call, by which point importConfigs() has
        run and the user's actual setting is visible - see
        test_deferred_check_respects_the_real_setting_once_loaded.

        Uses the real get_setting_value(), not a mock, to exercise the
        actual fallback chain."""
        with patch.object(conf, "mySettings", []), \
                patch("helper.apiPath", self._tmpdir + os.sep), \
                patch.object(helper, "SETTINGS_CACHE", {}), \
                patch.object(helper, "SETTINGS_SECONDARYCACHE", {}), \
                patch.object(helper, "SETTINGS_LASTCACHEDATE", 0), \
                patch("app_state.checkNewVersion", return_value=False) as mock_check:
            state = app_state.updateState()

        mock_check.assert_not_called()
        self.assertEqual(state.isNewVersionChecked, 0)
        self.assertTrue(state.checkVersionEnabled)

    def test_still_deferred_on_an_intervening_updateState_before_settings_load(self):
        """Real gap, caught in review: the first test above only exercises
        the "first time" (no previousState) branch's deferral. A SECOND
        updateState() call - while settings are still unresolved - goes
        through the "restore" branch instead (previousState now exists,
        written by the first call), which had its own, separate
        get_setting_value("CHECK_VERSION", True, ...) call using the
        setting's real default instead of None - meaning a restore-branch
        call landing before settings are actually available would
        silently assume enabled and (via the already-zeroed,
        carried-forward isNewVersionChecked) immediately fire the real
        check despite the setting being genuinely unresolved, not merely
        quiet-mode-skipped. Must keep deferring - and keep the timestamp
        at 0 - for as long as the setting stays unresolvable, regardless
        of which branch the call takes."""
        with patch.object(conf, "mySettings", []), \
                patch("helper.apiPath", self._tmpdir + os.sep), \
                patch.object(helper, "SETTINGS_CACHE", {}), \
                patch.object(helper, "SETTINGS_SECONDARYCACHE", {}), \
                patch.object(helper, "SETTINGS_LASTCACHEDATE", 0), \
                patch("app_state.checkNewVersion") as mock_check:
            first = app_state.updateState()
        self.assertEqual(first.isNewVersionChecked, 0)
        mock_check.assert_not_called()

        # Intervening call: settings are STILL unresolved (e.g. a
        # persistent NETALERTX_API letting app_state.json survive a
        # restart, racing a not-yet-reloaded table_settings.json) - must
        # go through the restore branch (previousState now exists from
        # the first call above) while still deferring.
        with patch.object(conf, "mySettings", []), \
                patch("helper.apiPath", self._tmpdir + os.sep), \
                patch.object(helper, "SETTINGS_CACHE", {}), \
                patch.object(helper, "SETTINGS_SECONDARYCACHE", {}), \
                patch.object(helper, "SETTINGS_LASTCACHEDATE", 0), \
                patch("app_state.checkNewVersion") as mock_check:
            second = app_state.updateState()
        mock_check.assert_not_called()
        self.assertEqual(second.isNewVersionChecked, 0)
        self.assertTrue(second.checkVersionEnabled)

        # Settings now genuinely available - the restore branch must
        # finally act on the real value, same as the already-covered
        # first-time-branch sequence.
        boolean_type = (
            '{"dataType": "boolean","elements": [{"elementType": "input",'
            '"elementOptions": [{ "type": "checkbox" }],"transformers": []}]}'
        )
        with patch.object(conf, "mySettings", [("CHECK_VERSION", "name", "general", boolean_type, "desc", "False")]), \
                patch.object(helper, "SETTINGS_SECONDARYCACHE", {}), \
                patch("app_state.checkNewVersion") as mock_check:
            third = app_state.updateState()
        self.assertFalse(third.checkVersionEnabled)
        mock_check.assert_not_called()

    def test_deferred_check_respects_the_real_setting_once_loaded(self):
        """The very next updateState() call after the deferred first one
        (test above) - simulating importConfigs() having since run, so
        conf.mySettings now has the real value - must act on it correctly:
        skip the check if the user's real value is False (the actual
        reported scenario), without waiting for the normal hourly gate."""
        boolean_type = (
            '{"dataType": "boolean","elements": [{"elementType": "input",'
            '"elementOptions": [{ "type": "checkbox" }],"transformers": []}]}'
        )
        with patch.object(conf, "mySettings", []), \
                patch("helper.apiPath", self._tmpdir + os.sep), \
                patch.object(helper, "SETTINGS_CACHE", {}), \
                patch.object(helper, "SETTINGS_SECONDARYCACHE", {}), \
                patch.object(helper, "SETTINGS_LASTCACHEDATE", 0), \
                patch("app_state.checkNewVersion") as mock_check:
            first = app_state.updateState()
        self.assertEqual(first.isNewVersionChecked, 0)
        mock_check.assert_not_called()

        with patch.object(conf, "mySettings", [("CHECK_VERSION", "name", "general", boolean_type, "desc", "False")]), \
                patch.object(helper, "SETTINGS_SECONDARYCACHE", {}), \
                patch("app_state.checkNewVersion") as mock_check:
            second = app_state.updateState()
        self.assertFalse(second.checkVersionEnabled)
        mock_check.assert_not_called()

    def test_deferred_check_fires_promptly_once_loaded_when_really_enabled(self):
        """Same deferred-then-resolved sequence as above, but the real
        value turns out to be True - must fire the check promptly on that
        second call, not wait for the hourly gate, confirming no
        regression for users who do want the check."""
        boolean_type = (
            '{"dataType": "boolean","elements": [{"elementType": "input",'
            '"elementOptions": [{ "type": "checkbox" }],"transformers": []}]}'
        )
        with patch.object(conf, "mySettings", []), \
                patch("helper.apiPath", self._tmpdir + os.sep), \
                patch.object(helper, "SETTINGS_CACHE", {}), \
                patch.object(helper, "SETTINGS_SECONDARYCACHE", {}), \
                patch.object(helper, "SETTINGS_LASTCACHEDATE", 0), \
                patch("app_state.checkNewVersion") as mock_check:
            first = app_state.updateState()
        self.assertEqual(first.isNewVersionChecked, 0)
        mock_check.assert_not_called()

        with patch.object(conf, "mySettings", [("CHECK_VERSION", "name", "general", boolean_type, "desc", "True")]), \
                patch.object(helper, "SETTINGS_SECONDARYCACHE", {}), \
                patch("app_state.checkNewVersion", return_value=False) as mock_check:
            second = app_state.updateState()
        self.assertTrue(second.checkVersionEnabled)
        mock_check.assert_called_once()

    def test_stale_secondarycache_entry_does_not_shadow_a_live_reload(self):
        """Real bug, caught in review: get_setting_value()'s
        SETTINGS_SECONDARYCACHE is never invalidated when conf.mySettings
        is replaced (only get_setting()'s own table_settings.json-mtime
        check clears it, and only as a side effect of an unrelated key) -
        yet importConfigs() rebuilds conf.mySettings every main-loop
        iteration specifically so a setting change applies without a
        restart. Without use_cache=False, a user disabling CHECK_VERSION
        via the UI (no restart) would never see it take effect for the
        rest of that container's uptime. Uses the real get_setting_value(),
        not a mock, since this is exactly what it's meant to catch."""
        helper.SETTINGS_SECONDARYCACHE["CHECK_VERSION"] = True
        self.addCleanup(helper.SETTINGS_SECONDARYCACHE.pop, "CHECK_VERSION", None)
        boolean_type = (
            '{"dataType": "boolean","elements": [{"elementType": "input",'
            '"elementOptions": [{ "type": "checkbox" }],"transformers": []}]}'
        )
        with patch.object(conf, "mySettings", [("CHECK_VERSION", "name", "general", boolean_type, "desc", "False")]), \
                patch("app_state.checkNewVersion") as mock_check:
            state = app_state.updateState()

        self.assertFalse(state.checkVersionEnabled)
        mock_check.assert_not_called()


if __name__ == "__main__":
    unittest.main()
