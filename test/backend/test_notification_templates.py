"""
NetAlertX Notification Template Tests

Tests text templates, HTML field selection and section header toggles in
construct_notifications(). All tests mock get_setting_value to avoid
database/config dependencies.

License: GNU GPLv3
"""

import os
import sys
from copy import deepcopy
from html.parser import HTMLParser
import unittest
from unittest.mock import patch

# Add the server directory to the path for imports
INSTALL_PATH = os.getenv("NETALERTX_APP", "/app")
sys.path.extend([f"{INSTALL_PATH}/server"])

from models.notification_instance import (
    XMLTokenError,
    construct_notifications,
    finalize_html,
)


class _TableDataParser(HTMLParser):
    """Collect table body cell text by row, decoding HTML entities."""

    def __init__(self):
        """Initialize table row and cell collection state."""
        super().__init__(convert_charrefs=True)
        self.rows = []
        self._row = None
        self._cell = None

    def handle_starttag(self, tag, attrs):
        """Begin collecting a row or one of its data cells."""
        if tag == "tr":
            self._row = []
        elif tag == "td" and self._row is not None:
            self._cell = []

    def handle_data(self, data):
        """Append text to the current data cell."""
        if self._cell is not None:
            self._cell.append(data)

    def handle_endtag(self, tag):
        """Store each completed data cell and row."""
        if tag == "td" and self._cell is not None:
            self._row.append("".join(self._cell).strip())
            self._cell = None
        elif tag == "tr" and self._row is not None:
            if self._row:
                self.rows.append(self._row)
            self._row = None


def _make_json(section, devices, column_names, title="Test Section"):
    """Helper to build the JSON structure expected by construct_notifications."""
    return {
        section: devices,
        f"{section}_meta": {
            "title": title,
            "columnNames": column_names,
        },
    }


SAMPLE_NEW_DEVICES = [
    {
        "devName": "MyPhone",
        "eveMac": "aa:bb:cc:dd:ee:ff",
        "devVendor": "",
        "eveIp": "192.168.1.42",
        "eveDateTime": "2025-01-15 10:30:00",
        "eveEventType": "New Device",
        "devComments": "",
    },
    {
        "devName": "Laptop",
        "eveMac": "11:22:33:44:55:66",
        "devVendor": "Dell",
        "eveIp": "192.168.1.99",
        "eveDateTime": "2025-01-15 11:00:00",
        "eveEventType": "New Device",
        "devComments": "Office",
    },
]

NEW_DEVICE_COLUMNS = ["devName", "eveMac", "devVendor", "eveIp", "eveDateTime", "eveEventType", "devComments"]


class TestConstructNotificationsTemplates(unittest.TestCase):
    """Tests for template substitution in construct_notifications."""

    def _setting_factory(self, overrides=None):
        """Return a mock get_setting_value that resolves from overrides dict."""
        settings = overrides or {}

        def mock_get(key, **kwargs):
            return settings.get(key, "")

        return mock_get

    # -----------------------------------------------------------------
    # Empty section should always return ("", "") regardless of settings
    # -----------------------------------------------------------------
    @patch("models.notification_instance.get_setting_value")
    def test_empty_section_returns_empty(self, mock_setting):
        mock_setting.return_value = ""
        json_data = _make_json("new_devices", [], [])
        html, text, preheader_preview = construct_notifications(json_data, "new_devices")
        self.assertEqual(html, "")
        self.assertEqual(text, "")
        self.assertEqual(preheader_preview, "")

    # -----------------------------------------------------------------
    # Legacy fallback: no template → vertical Header: Value per device
    # -----------------------------------------------------------------
    @patch("models.notification_instance.get_setting_value")
    def test_legacy_fallback_no_template(self, mock_setting):
        mock_setting.side_effect = self._setting_factory({
            "NTFPRCS_TEXT_SECTION_HEADERS": True,
            "NTFPRCS_TEXT_TEMPLATE_new_devices": "",
        })

        json_data = _make_json(
            "new_devices", SAMPLE_NEW_DEVICES, NEW_DEVICE_COLUMNS, "🆕 New devices"
        )
        html, text, preheader_preview = construct_notifications(json_data, "new_devices")

        # Section header must be present
        self.assertIn("🆕 New devices", text)
        self.assertIn("---------", text)

        # Legacy format: each header appears as "Header: \tValue"
        self.assertIn("eveMac:", text)
        self.assertIn("aa:bb:cc:dd:ee:ff", text)
        self.assertIn("devName:", text)
        self.assertIn("MyPhone", text)

        # HTML must still be generated
        self.assertNotEqual(html, "")

    # -----------------------------------------------------------------
    # Template substitution: single-line format per device
    # -----------------------------------------------------------------
    @patch("models.notification_instance.get_setting_value")
    def test_template_substitution(self, mock_setting):
        mock_setting.side_effect = self._setting_factory({
            "NTFPRCS_TEXT_SECTION_HEADERS": True,
            "NTFPRCS_TEXT_TEMPLATE_new_devices": "{devName} ({eveMac}) - {eveIp}",
        })

        json_data = _make_json(
            "new_devices", SAMPLE_NEW_DEVICES, NEW_DEVICE_COLUMNS, "🆕 New devices"
        )
        _, text, _ = construct_notifications(json_data, "new_devices")

        self.assertIn("MyPhone (aa:bb:cc:dd:ee:ff) - 192.168.1.42", text)
        self.assertIn("Laptop (11:22:33:44:55:66) - 192.168.1.99", text)

    # -----------------------------------------------------------------
    # Missing field: {NonExistent} left as-is (safe failure)
    # -----------------------------------------------------------------
    @patch("models.notification_instance.get_setting_value")
    def test_missing_field_safe_failure(self, mock_setting):
        mock_setting.side_effect = self._setting_factory({
            "NTFPRCS_TEXT_SECTION_HEADERS": True,
            "NTFPRCS_TEXT_TEMPLATE_new_devices": "{devName} - {NonExistent}",
        })

        json_data = _make_json(
            "new_devices", SAMPLE_NEW_DEVICES, NEW_DEVICE_COLUMNS, "🆕 New devices"
        )
        _, text, _ = construct_notifications(json_data, "new_devices")

        self.assertIn("MyPhone - {NonExistent}", text)
        self.assertIn("Laptop - {NonExistent}", text)

    # -----------------------------------------------------------------
    # Section headers disabled: no title/separator in text output
    # -----------------------------------------------------------------
    @patch("models.notification_instance.get_setting_value")
    def test_section_headers_disabled(self, mock_setting):
        mock_setting.side_effect = self._setting_factory({
            "NTFPRCS_TEXT_SECTION_HEADERS": False,
            "NTFPRCS_TEXT_TEMPLATE_new_devices": "{devName} ({eveMac})",
        })

        json_data = _make_json(
            "new_devices", SAMPLE_NEW_DEVICES, NEW_DEVICE_COLUMNS, "🆕 New devices"
        )
        _, text, _ = construct_notifications(json_data, "new_devices")

        self.assertNotIn("🆕 New devices", text)
        self.assertNotIn("---------", text)
        # Template output still present
        self.assertIn("MyPhone (aa:bb:cc:dd:ee:ff)", text)

    # -----------------------------------------------------------------
    # Section headers enabled (default when setting absent/empty)
    # -----------------------------------------------------------------
    @patch("models.notification_instance.get_setting_value")
    def test_section_headers_default_enabled(self, mock_setting):
        # Simulate setting not configured (returns empty string)
        mock_setting.side_effect = self._setting_factory({})

        json_data = _make_json(
            "new_devices", SAMPLE_NEW_DEVICES, NEW_DEVICE_COLUMNS, "🆕 New devices"
        )
        _, text, _ = construct_notifications(json_data, "new_devices")

        # Headers should be shown by default
        self.assertIn("🆕 New devices", text)
        self.assertIn("---------", text)

    # -----------------------------------------------------------------
    # Mixed valid and invalid fields in same template
    # -----------------------------------------------------------------
    @patch("models.notification_instance.get_setting_value")
    def test_mixed_valid_and_invalid_fields(self, mock_setting):
        mock_setting.side_effect = self._setting_factory({
            "NTFPRCS_TEXT_SECTION_HEADERS": True,
            "NTFPRCS_TEXT_TEMPLATE_new_devices": "{devName} ({BadField}) - {eveIp}",
        })

        json_data = _make_json(
            "new_devices", SAMPLE_NEW_DEVICES, NEW_DEVICE_COLUMNS, "🆕 New devices"
        )
        _, text, _ = construct_notifications(json_data, "new_devices")

        self.assertIn("MyPhone ({BadField}) - 192.168.1.42", text)

    # -----------------------------------------------------------------
    # Down devices section uses same column names as all other sections
    # -----------------------------------------------------------------
    @patch("models.notification_instance.get_setting_value")
    def test_down_devices_template(self, mock_setting):
        mock_setting.side_effect = self._setting_factory({
            "NTFPRCS_TEXT_SECTION_HEADERS": True,
            "NTFPRCS_TEXT_TEMPLATE_down_devices": "{devName} ({eveMac}) down since {eveDateTime}",
        })

        down_devices = [
            {
                "devName": "Router",
                "eveMac": "ff:ee:dd:cc:bb:aa",
                "devVendor": "Cisco",
                "eveIp": "10.0.0.1",
                "eveDateTime": "2025-01-15 08:00:00",
                "eveEventType": "Device Down",
                "devComments": "",
            }
        ]
        columns = ["devName", "eveMac", "devVendor", "eveIp", "eveDateTime", "eveEventType", "devComments"]

        json_data = _make_json("down_devices", down_devices, columns, "🔴 Down devices")
        _, text, _ = construct_notifications(json_data, "down_devices")

        self.assertIn("Router (ff:ee:dd:cc:bb:aa) down since 2025-01-15 08:00:00", text)

    # -----------------------------------------------------------------
    # Down reconnected section uses same unified column names
    # -----------------------------------------------------------------
    @patch("models.notification_instance.get_setting_value")
    def test_down_reconnected_template(self, mock_setting):
        mock_setting.side_effect = self._setting_factory({
            "NTFPRCS_TEXT_SECTION_HEADERS": True,
            "NTFPRCS_TEXT_TEMPLATE_down_reconnected": "{devName} ({eveMac}) reconnected at {eveDateTime}",
        })

        reconnected = [
            {
                "devName": "Switch",
                "eveMac": "aa:11:bb:22:cc:33",
                "devVendor": "Netgear",
                "eveIp": "10.0.0.2",
                "eveDateTime": "2025-01-15 09:30:00",
                "eveEventType": "Down Reconnected",
                "devComments": "",
            }
        ]
        columns = ["devName", "eveMac", "devVendor", "eveIp", "eveDateTime", "eveEventType", "devComments"]

        json_data = _make_json("down_reconnected", reconnected, columns, "🔁 Reconnected down devices")
        _, text, _ = construct_notifications(json_data, "down_reconnected")

        self.assertIn("Switch (aa:11:bb:22:cc:33) reconnected at 2025-01-15 09:30:00", text)

    # -----------------------------------------------------------------
    # HTML output is unchanged regardless of template config
    # -----------------------------------------------------------------
    @patch("models.notification_instance.get_setting_value")
    def test_html_unchanged_with_template(self, mock_setting):
        # Get HTML without template
        mock_setting.side_effect = self._setting_factory({
            "NTFPRCS_TEXT_SECTION_HEADERS": True,
            "NTFPRCS_TEXT_TEMPLATE_new_devices": "",
        })
        json_data = _make_json(
            "new_devices", SAMPLE_NEW_DEVICES, NEW_DEVICE_COLUMNS, "🆕 New devices"
        )
        html_without, _, _ = construct_notifications(json_data, "new_devices")

        # Get HTML with template
        mock_setting.side_effect = self._setting_factory({
            "NTFPRCS_TEXT_SECTION_HEADERS": True,
            "NTFPRCS_TEXT_TEMPLATE_new_devices": "{devName} ({eveMac})",
        })
        html_with, _, _ = construct_notifications(json_data, "new_devices")

        self.assertEqual(html_without, html_with)

    # -----------------------------------------------------------------
    # HTML output escapes free-text device values while text stays raw
    # -----------------------------------------------------------------
    @patch("models.notification_instance.get_setting_value")
    def test_html_escapes_free_text_values(self, mock_setting):
        mock_setting.side_effect = self._setting_factory({
            "NTFPRCS_TEXT_SECTION_HEADERS": True,
            "NTFPRCS_TEXT_TEMPLATE_new_devices": "",
        })

        devices = [
            {
                "devName": "Meta Quest <Pro",
                "eveMac": "aa:bb:cc:dd:ee:ff",
                "devVendor": "Meta",
                "eveIp": "192.168.1.42",
                "eveDateTime": "2025-01-15 10:30:00",
                "eveEventType": "New Device",
                "devComments": "values <=2 break things",
            }
        ]
        json_data = _make_json(
            "new_devices", devices, NEW_DEVICE_COLUMNS, "🆕 New devices"
        )

        html, text, _ = construct_notifications(json_data, "new_devices")

        self.assertIn("Meta Quest &lt;Pro", html)
        self.assertIn("values &lt;=2 break things", html)
        self.assertNotIn("Meta Quest <Pro", html)
        self.assertNotIn("values <=2 break things", html)
        self.assertIn("Meta Quest <Pro", text)
        self.assertIn("values <=2 break things", text)

    # -----------------------------------------------------------------
    # Final HTML escapes preheaders and tolerates indent failures
    # -----------------------------------------------------------------
    @patch("models.notification_instance.mylog")
    @patch("models.notification_instance.indent")
    def test_finalize_html_escapes_preheader_and_falls_back(self, mock_indent, mock_mylog):
        mock_indent.side_effect = XMLTokenError("broken html")

        # The mock forces the pretty-print failure so we can assert the raw
        # fallback HTML returned after PREHEADER replacement.
        template = "<html><body><span>PREHEADER</span>broken < content</body></html>"
        expected_html = template.replace(
            "PREHEADER",
            "Meta Quest &lt;Pro" + (" &zwnj;&#8199;" * 47),
        )
        final_html = finalize_html(template, ["Meta Quest <Pro"])

        self.assertEqual(final_html, expected_html)
        mock_indent.assert_called_once()
        mock_mylog.assert_called_once_with(
            "none",
            "[Notification] Failed to pretty-print HTML report, sending unindented HTML instead: broken html",
        )


    @patch("models.notification_instance.get_setting_value")
    def test_html_fields_selection_and_order(self, mock_setting):
        """Verify selected field order and one-to-three-field preview output."""
        json_data = _make_json("new_devices", SAMPLE_NEW_DEVICES, NEW_DEVICE_COLUMNS)
        original = deepcopy(json_data)
        preview_cases = [
            (["eveIp"], "192.168.1.42; 192.168.1.99"),
            (["eveIp", "devName"], "192.168.1.42 • MyPhone; 192.168.1.99 • Laptop"),
            (
                ["eveIp", "devName", "eveMac"],
                "192.168.1.42 • MyPhone • aa:bb:cc:dd:ee:ff; "
                "192.168.1.99 • Laptop • 11:22:33:44:55:66",
            ),
        ]

        for fields, expected_preview in preview_cases:
            with self.subTest(fields=fields):
                mock_setting.side_effect = self._setting_factory({
                    "NTFPRCS_HTML_FIELDS_new_devices": fields,
                    "NTFPRCS_TEXT_TEMPLATE_new_devices": "{devName} - {devComments}",
                })
                html, text, preview = construct_notifications(json_data, "new_devices")

                field_positions = [html.index(f">{field}</th>") for field in fields]
                self.assertEqual(field_positions, sorted(field_positions))
                self.assertNotIn(">devComments</th>", html)
                self.assertNotIn("Office", html)
                self.assertIn("Laptop - Office", text)
                self.assertEqual(preview, f"Test Section: {expected_preview}")
                self.assertEqual(json_data, original)

    @patch("models.notification_instance.get_setting_value")
    def test_html_fields_selection_across_all_sections(self, mock_setting):
        """Verify selected fields, row values, and text/JSON stability in all sections."""
        device_columns = NEW_DEVICE_COLUMNS
        plugin_columns = [
            "plugin",
            "objectPrimaryId",
            "objectSecondaryId",
            "dateTimeChanged",
            "watchedValue1",
            "watchedValue2",
            "watchedValue3",
            "watchedValue4",
            "status",
        ]
        plugin_rows = [
            {
                "plugin": "ExamplePlugin",
                "objectPrimaryId": "device-1",
                "objectSecondaryId": "sensor-1",
                "dateTimeChanged": "2025-01-15 12:00:00",
                "watchedValue1": "10.20.30.40",
                "watchedValue2": "online",
                "watchedValue3": "",
                "watchedValue4": "",
                "status": "changed",
            }
        ]
        sections = [
            (
                "new_devices",
                "New Device",
                ["eveIp", "devName"],
                "{devName} - {eveEventType}",
            ),
            (
                "down_devices",
                "Device Down",
                ["eveMac", "eveDateTime"],
                "{devName} - {eveEventType}",
            ),
            (
                "down_reconnected",
                "Down Reconnected",
                ["eveEventType", "eveIp"],
                "{devName} - {eveEventType}",
            ),
            (
                "events",
                "Connected",
                ["devVendor", "eveEventType", "devName"],
                "{devName} - {eveEventType}",
            ),
            (
                "plugins",
                None,
                ["watchedValue1", "status", "plugin"],
                "{plugin} - {watchedValue1} - {status}",
            ),
        ]

        for section, event_type, selected_fields, text_template in sections:
            with self.subTest(section=section):
                if section == "plugins":
                    rows = plugin_rows
                    columns = plugin_columns
                else:
                    rows = [
                        {
                            **SAMPLE_NEW_DEVICES[0],
                            "eveEventType": event_type,
                            "devVendor": "Test Vendor",
                        }
                    ]
                    columns = device_columns

                json_data = _make_json(section, rows, columns)
                original = deepcopy(json_data)
                mock_setting.side_effect = self._setting_factory({
                    "NTFPRCS_TEXT_SECTION_HEADERS": False,
                    f"NTFPRCS_TEXT_TEMPLATE_{section}": text_template,
                    f"NTFPRCS_HTML_FIELDS_{section}": selected_fields,
                })
                html, text, _ = construct_notifications(json_data, section)

                field_positions = [html.index(f">{field}</th>") for field in selected_fields]
                self.assertEqual(field_positions, sorted(field_positions))
                for field in columns:
                    if field not in selected_fields:
                        self.assertNotIn(f">{field}</th>", html)

                table_parser = _TableDataParser()
                table_parser.feed(html)
                expected_cells = [str(rows[0][field]) for field in selected_fields]
                self.assertEqual(table_parser.rows, [expected_cells])

                mock_setting.side_effect = self._setting_factory({
                    "NTFPRCS_TEXT_SECTION_HEADERS": False,
                    f"NTFPRCS_TEXT_TEMPLATE_{section}": text_template,
                })
                _, text_without_html_selection, _ = construct_notifications(
                    json_data, section
                )
                self.assertEqual(text, text_without_html_selection)
                self.assertEqual(json_data, original)

    @patch("models.notification_instance.get_setting_value")
    def test_html_fields_default_and_invalid_fallback(self, mock_setting):
        json_data = _make_json("new_devices", SAMPLE_NEW_DEVICES, NEW_DEVICE_COLUMNS)
        mock_setting.side_effect = self._setting_factory()
        default = construct_notifications(json_data, "new_devices")

        for fields in ([], ["unknown"], "devName", None):
            with self.subTest(fields=fields):
                mock_setting.side_effect = self._setting_factory({
                    "NTFPRCS_HTML_FIELDS_new_devices": fields,
                })
                self.assertEqual(construct_notifications(json_data, "new_devices"), default)

    @patch("models.notification_instance.get_setting_value")
    def test_html_fields_ignore_unknown_and_duplicate_fields(self, mock_setting):
        json_data = _make_json("new_devices", SAMPLE_NEW_DEVICES, NEW_DEVICE_COLUMNS)
        mock_setting.side_effect = self._setting_factory({
            "NTFPRCS_HTML_FIELDS_new_devices": ["devName", "eveIp"],
        })
        expected = construct_notifications(json_data, "new_devices")
        mock_setting.side_effect = self._setting_factory({
            "NTFPRCS_HTML_FIELDS_new_devices": ["devName", "unknown", "eveIp", "devName"],
        })
        self.assertEqual(construct_notifications(json_data, "new_devices"), expected)

    @patch("models.notification_instance.get_setting_value")
    def test_html_fields_section_specific_and_escaped(self, mock_setting):
        devices = [{**SAMPLE_NEW_DEVICES[0], "devName": "<script>alert(1)</script>"}]
        mock_setting.side_effect = self._setting_factory({
            "NTFPRCS_HTML_FIELDS_new_devices": ["devName"],
        })
        new_json = _make_json("new_devices", devices, NEW_DEVICE_COLUMNS)
        down_json = _make_json("down_devices", devices, NEW_DEVICE_COLUMNS)
        html, text, _ = construct_notifications(new_json, "new_devices")
        down_html, _, _ = construct_notifications(down_json, "down_devices")

        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", html)
        self.assertNotIn("<script>", html)
        self.assertNotIn(">eveIp</th>", html)
        self.assertIn(">eveIp</th>", down_html)
        self.assertIn("<script>alert(1)</script>", text)


if __name__ == "__main__":
    unittest.main()
