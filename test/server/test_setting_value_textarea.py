"""Regression tests for the textarea escape round-trip (issue: ntfy/notification
templates showing literal "\\n" instead of real line breaks).

front/js/settings_utils.js's textarea save handler encodes a string-typed
textarea value with `JSON.stringify(value).slice(1, -1)` before it's written
to app.conf (one setting per line, so a multi-line value must be collapsed
onto one line first). `decode_textarea_escapes()` is the matching decode for
any backend consumer that wants the real, multi-line value back - most
notably `setting_value_to_python_type()`, which is what
`get_setting_value()` uses to read a notification template setting.
"""
import json

from helper import decode_textarea_escapes, setting_value_to_python_type

TEXTAREA_STRING_SET_TYPE = json.dumps({
    "dataType": "string",
    "elements": [
        {"elementType": "textarea", "elementOptions": [], "transformers": []}
    ],
})

INPUT_STRING_SET_TYPE = json.dumps({
    "dataType": "string",
    "elements": [
        {"elementType": "input", "elementOptions": [], "transformers": []}
    ],
})


class TestDecodeTextareaEscapes:
    def test_decodes_literal_newline_escape_to_real_newline(self):
        assert decode_textarea_escapes("line1\\nline2") == "line1\nline2"

    def test_round_trips_with_the_frontend_encoder(self):
        original = "Apple-TV\n192.168.10.249\nVLAN_Trusted\n64:c0:45:00:cb:52\n"
        encoded = json.dumps(original)[1:-1]  # mirrors JSON.stringify(...).slice(1, -1)
        assert decode_textarea_escapes(encoded) == original

    def test_decoding_twice_is_stable_no_compounding(self):
        """A value already decoded (real newlines) must not look like it
        needs decoding again - re-running the save/load cycle on an
        untouched field must not keep escaping it further."""
        once = decode_textarea_escapes("a\\nb")
        encoded_again = json.dumps(once)[1:-1]
        assert encoded_again == "a\\nb"

    def test_falls_back_to_raw_value_on_invalid_escape(self):
        trailing_backslash = "some text ending in backslash\\"
        assert decode_textarea_escapes(trailing_backslash) == trailing_backslash

    def test_empty_string_unchanged(self):
        assert decode_textarea_escapes("") == ""

    def test_non_string_passthrough(self):
        assert decode_textarea_escapes(None) is None
        assert decode_textarea_escapes(5) == 5


class TestSettingValueToPythonTypeTextareaDecoding:
    def test_textarea_string_setting_decodes_escaped_newlines(self):
        value = setting_value_to_python_type(
            TEXTAREA_STRING_SET_TYPE, "{devName}\\n{eveIp}\\n{devVlan}"
        )
        assert value == "{devName}\n{eveIp}\n{devVlan}"

    def test_textarea_with_no_escapes_is_unaffected(self):
        value = setting_value_to_python_type(TEXTAREA_STRING_SET_TYPE, "{devName} - {eveIp}")
        assert value == "{devName} - {eveIp}"

    def test_plain_input_string_setting_is_not_decoded(self):
        """Only the textarea elementType is ever JSON-escaped on save by
        settings_utils.js - a plain input field's literal backslash-n must
        be left alone, not treated as an escape sequence."""
        value = setting_value_to_python_type(INPUT_STRING_SET_TYPE, "C:\\new_folder")
        assert value == "C:\\new_folder"
