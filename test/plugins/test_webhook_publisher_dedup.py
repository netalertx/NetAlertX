"""
Tests for _publisher_webhook/webhook.py's main() publisher-dedup wiring -
it must ask NotificationInstance for only its own undelivered notifications
and mark every notification it attempts as published (success or failure),
so a container restart landing mid-cycle can't cause Webhook to resend a
notification it already handled.

Run from inside the NetAlertX container, or locally - NetAlertX-specific
modules are stubbed out automatically before the script is imported.

    pytest test/plugins/test_webhook_publisher_dedup.py -v
"""

import os
import sys
import tempfile
import types
from unittest.mock import MagicMock, patch

_tmp_log = tempfile.mkdtemp()

_stubbed_module_names = []


def _stub(name: str, **attrs):
    """Register a fake module with the given attributes in sys.modules, for
    the duration of webhook.py's import below, unless the real module is
    already present."""
    if name not in sys.modules:
        mod = types.ModuleType(name)
        for k, v in attrs.items():
            setattr(mod, k, v)
        sys.modules[name] = mod
        _stubbed_module_names.append(name)


_stub("pytz", timezone=lambda tz: tz)
_stub("conf", tz=None)
_stub("const", confFileName="app.conf", logPath=_tmp_log)
_stub("plugin_helper", Plugin_Objects=MagicMock, handleEmpty=lambda v: v)
_stub("logger", mylog=lambda *a: None, Logger=MagicMock)
_stub("helper", get_setting_value=lambda k: "UTC" if k == "TIMEZONE" else "", write_file=lambda *a: None)
_stub("utils")
_stub("utils.datetime_utils", timeNowUTC=lambda: "2026-01-01 00:00:00")
_stub("models")
_stub("models.notification_instance", NotificationInstance=MagicMock)
_stub("database", DB=MagicMock)

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "server", "plugins", "_publisher_webhook"))

import webhook  # noqa: E402

# Stops these fake entries from shadowing the real modules for other test
# files collected later in the same pytest session (webhook's own
# module-level `from x import y` bindings are already resolved by now).
for _name in _stubbed_module_names:
    sys.modules.pop(_name, None)


class TestMainPublisherDedup:
    """main() must ask for only its own undelivered notifications and mark
    every notification it attempts as published - webhook.send() has no
    structured success/failure signal at all (it returns raw curl
    stdout/stderr), so dedup can only be attempt-based here, matching the
    rest of the publishers."""

    def _run_main_with_two_notifications(self, send_results):
        """Run main() against two fake notifications, with send() replaced
        by a mock yielding `send_results` in order; returns the mocked
        NotificationInstance so getNew()/markPublished() calls can be
        inspected."""
        notifications = MagicMock()
        notifications.getNew.return_value = [
            {"GUID": "guid-a", "Text": "a", "HTML": "<p>a</p>", "JSON": "{}"},
            {"GUID": "guid-b", "Text": "b", "HTML": "<p>b</p>", "JSON": "{}"},
        ]

        with patch("webhook.NotificationInstance", return_value=notifications), \
                patch("webhook.check_config", return_value=True), \
                patch("webhook.DB"), \
                patch("webhook.Plugin_Objects", return_value=MagicMock()), \
                patch("webhook.send", side_effect=send_results):
            webhook.main()

        return notifications

    def test_getNew_is_called_with_own_plugin_name(self):
        """getNew() must be scoped to this publisher's own plugin name, not
        called with no argument (which would return every publisher's
        still-unprocessed rows)."""
        notifications = self._run_main_with_two_notifications([("ok", ""), ("ok", "")])
        notifications.getNew.assert_called_once_with(webhook.pluginName)

    def test_mark_published_called_for_every_notification_even_on_failure(self):
        """markPublished() must fire for both notifications, including the
        one whose send() result looks like a failure - webhook.send() has
        no structured success/failure signal, so dedup here is
        attempt-based regardless of outcome."""
        notifications = self._run_main_with_two_notifications([
            ("", ""),
            ("", "curl: (7) Failed to connect"),
        ])

        marked_guids = [c.args[0] for c in notifications.markPublished.call_args_list]
        assert marked_guids == ["guid-a", "guid-b"]
        for call in notifications.markPublished.call_args_list:
            assert call.args[1] == webhook.pluginName
