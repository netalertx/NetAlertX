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

    def test_lone_surrogate_falls_back_to_raw_value(self):
        """A "\\ud800" escape with no matching low surrogate is valid JSON
        syntax but not a valid Unicode scalar value - json.loads() happily
        returns it, but encoding it to UTF-8 later (e.g. the notification
        report writer's strict text-file write) would raise
        UnicodeEncodeError. Must fall back to the raw value instead of
        handing the caller a string that will crash on write."""
        value_with_lone_surrogate = "good text\\ud800more text"
        result = decode_textarea_escapes(value_with_lone_surrogate)
        assert result == value_with_lone_surrogate
        result.encode("utf-8")  # must not raise

    def test_valid_surrogate_pair_still_decodes(self):
        """A properly paired surrogate (a real non-BMP character, e.g.
        an emoji) is valid UTF-8-encodable text and must still decode -
        the fix must reject only an unpaired surrogate, not all \\uXXXX
        escapes in that range."""
        value_with_emoji = json.dumps("before\U0001F600after")[1:-1]
        result = decode_textarea_escapes(value_with_emoji)
        assert result == "before\U0001F600after"
        result.encode("utf-8")  # must not raise


class TestSettingValueToPythonTypeTextareaDecoding:
    def test_textarea_string_setting_decodes_escaped_newlines(self):
        value = setting_value_to_python_type(
            TEXTAREA_STRING_SET_TYPE, "{devName}\\n{eveIp}\\n{devVlan}"
        )
        assert value == "{devName}\n{eveIp}\n{devVlan}"

    def test_textarea_with_no_escapes_is_unaffected(self):
        value = setting_value_to_python_type(TEXTAREA_STRING_SET_TYPE, "{devName} - {eveIp}")
        assert value == "{devName} - {eveIp}"

    def test_textarea_with_lone_surrogate_is_usable_by_the_report_writer(self):
        """End-to-end guard for the path get_setting_value() takes for
        NTFPRCS_TEXT_TEMPLATE_* - the value this returns is later written to
        a strict-UTF-8 text file by send_api()/write_file()
        (notification_instance.py). A lone surrogate must never reach that
        write, or it crashes the whole main loop (helper.py's
        decode_textarea_escapes() falls back to raw to prevent this)."""
        value = setting_value_to_python_type(
            TEXTAREA_STRING_SET_TYPE, "{devName}\\ud800\\n{eveIp}"
        )
        value.encode("utf-8")  # must not raise

    def test_plain_input_string_setting_is_not_decoded(self):
        """Only the textarea elementType is ever JSON-escaped on save by
        settings_utils.js - a plain input field's literal backslash-n must
        be left alone, not treated as an escape sequence."""
        value = setting_value_to_python_type(INPUT_STRING_SET_TYPE, "C:\\new_folder")
        assert value == "C:\\new_folder"

    def test_skip_textarea_decode_preserves_env_override_value(self):
        """An environment-variable-overridden textarea setting was never
        passed through settings_utils.js's save-time JSON escaping - a
        literal "C:\\new_folder" value set this way must not be
        reinterpreted as an escape sequence."""
        value = setting_value_to_python_type(
            TEXTAREA_STRING_SET_TYPE, "C:\\new_folder", skip_textarea_decode=True
        )
        assert value == "C:\\new_folder"

    def test_skip_textarea_decode_defaults_to_false(self):
        """Existing callers (e.g. plugin_utils.py) that don't pass the new
        parameter must keep decoding, unchanged."""
        value = setting_value_to_python_type(TEXTAREA_STRING_SET_TYPE, "a\\nb")
        assert value == "a\nb"


class TestSettingValueToPythonTypeQuoteHandling:
    """setting_value_to_python_type() parses set_type in either of its two
    real quoting styles - already-valid JSON (double-quoted), or
    Python-dict-repr style (single-quoted, used by some plugins' config.json).
    A blind global single-to-double-quote swap (the original implementation)
    corrupts the second style the moment any single-quoted value itself
    contains a literal double quote - confirmed on a real setting,
    CUSTPROP_actions, whose own set_type embeds raw HTML
    ('<i class="far fa-trash-alt"></i>') inside a single-quoted value. This
    is the same bug already fixed on the PHP side
    (front/php/server/util.php's parseSetTypeDescriptor())."""

    REAL_CUSTPROP_ACTIONS_SET_TYPE = (
        "{'dataType': 'none', 'elements': ["
        "{'elementType': 'span', 'elementOptions': ["
        "{'cssClasses': 'input-group-addon pointer actionIcon'}, "
        '{\'placeholder\': \'<i class="far fa-trash-alt"></i>\'}, '
        "{'onClick': 'removeDataTableRow(this)'}], 'transformers': []}]}"
    )

    def test_parses_a_real_setType_with_embedded_html_quotes(self):
        """No dataType/elementType combination in this set_type has a
        handled branch (it's a 'none'/'span' action-icon descriptor, not a
        real input), so the only thing this asserts is that parsing the
        descriptor itself doesn't raise - the unfixed code raises
        json.decoder.JSONDecodeError here instead of reaching this line at
        all, since its blind quote-swap corrupts the embedded HTML
        double-quotes before json.loads() ever sees valid JSON."""
        value = setting_value_to_python_type(self.REAL_CUSTPROP_ACTIONS_SET_TYPE, "ignored")
        assert value == "----not processed----"

    def test_plain_single_quoted_set_type_still_parses(self):
        """A plain Python-dict-repr-style set_type with no special
        characters still parses correctly via the fallback swap."""
        plain = "{'dataType': 'string', 'elements': [{'elementType': 'input'}]}"
        value = setting_value_to_python_type(plain, "hello")
        assert value == "hello"

    def test_double_quoted_set_type_with_an_apostrophe_in_its_own_text_still_parses(self):
        """The double-quoted-JSON style never needed the swap at all - a
        literal apostrophe in its own text (e.g. a label reading "don't")
        must not be touched by whichever path handles the single-quoted
        style."""
        set_type = json.dumps({
            "dataType": "string",
            "elements": [{"elementType": "input", "label": "Don't touch"}],
        })
        value = setting_value_to_python_type(set_type, "hello")
        assert value == "hello"


class TestGetSettingValueSkipsDecodeForEnvOverride:
    """get_setting_value() must thread conf.mySettings's own
    overriddenByEnv flag (tuple index 8) through to
    setting_value_to_python_type() so an env-set textarea value is never
    run through decode_textarea_escapes()."""

    def test_env_overridden_textarea_value_is_not_decoded(self, monkeypatch):
        import helper as helper_module
        import conf

        helper_module.SETTINGS_SECONDARYCACHE.clear()
        monkeypatch.setattr(
            conf,
            "mySettings",
            [("NEWDEV_devComments", "name", "desc", TEXTAREA_STRING_SET_TYPE,
              "options", "C:\\new_folder", "group", "[]", 1)],
            raising=False,
        )
        value = helper_module.get_setting_value("NEWDEV_devComments")
        assert value == "C:\\new_folder"

    def test_non_overridden_textarea_value_still_decodes(self, monkeypatch):
        import helper as helper_module
        import conf

        helper_module.SETTINGS_SECONDARYCACHE.clear()
        monkeypatch.setattr(
            conf,
            "mySettings",
            [("NEWDEV_devComments", "name", "desc", TEXTAREA_STRING_SET_TYPE,
              "options", "a\\nb", "group", "[]", 0)],
            raising=False,
        )
        value = helper_module.get_setting_value("NEWDEV_devComments")
        assert value == "a\nb"
