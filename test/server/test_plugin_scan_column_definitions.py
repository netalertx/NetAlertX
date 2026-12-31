"""
Tests for how database_column_definitions entries name the fourteen ScanFields
columns.

An entry's "column" is the Plugins_* table / GraphQL column it describes, the
same as for objectPrimaryId or watchedValue1. For the ScanFields values that is
the scan* column (scanName, scanPresence, ...), so the Plugin View can show them
and the entry maps to the CurrentScan column of the same name without declaring
"mapped_to_column".
"""

import os
import sys
from types import SimpleNamespace

import pytest

INSTALL_PATH = os.getenv("NETALERTX_APP", "/app")
sys.path.extend([f"{INSTALL_PATH}/server/plugins", f"{INSTALL_PATH}/server"])

from plugin import (  # noqa: E402
    _group_definitions_by_target,
    _resolve_column_value,
    _resolve_target_values,
)
from plugin_helper import SCAN_FIELDS_NAMES, SCAN_FIELDS_TO_CURRENTSCAN_COLUMN  # noqa: E402


def _event(**overrides):
    """Return an event stand-in with every ScanFields attribute "null" unless overridden."""
    values = {name: "null" for name in SCAN_FIELDS_NAMES}
    values.update(watched1="legacy-name")
    values.update(overrides)
    return SimpleNamespace(**values)


@pytest.mark.parametrize("attribute,column", list(SCAN_FIELDS_TO_CURRENTSCAN_COLUMN.items()))
class TestScanColumnNaming:
    def test_scan_column_maps_to_itself_without_mapped_to_column(self, attribute, column):
        definition = {"column": column}
        assert _group_definitions_by_target([definition]) == {column: [definition]}

    def test_scan_column_reads_its_scan_field_value(self, attribute, column):
        event = _event(**{attribute: f"value-{attribute}"})
        assert _resolve_column_value({"column": column}, event) == [f"value-{attribute}"]

    def test_attribute_name_is_not_a_column(self, attribute, column):
        assert _group_definitions_by_target([{"column": attribute}]) == {}


class TestNotSuppliedImportBehaviorValues:
    """A "null" import-behavior value must become the CurrentScan default, not reach the INSERT.

    scanPresence / scanCreatesDevice carry CHECK (col IN (0, 1)), and the mapping
    INSERT is "INSERT OR IGNORE", so a literal "null" would drop the whole row silently.
    """

    @pytest.mark.parametrize("attribute,column,default", [
        ("presence", "scanPresence", 1),
        ("createsDevice", "scanCreatesDevice", 1),
        ("notificationMode", "scanNotificationMode", "normal"),
    ])
    def test_not_supplied_value_becomes_the_default(self, attribute, column, default):
        event = _event(**{attribute: "null"})
        assert _resolve_target_values("TST", column, [{"column": column}], event, set()) == [default]

    @pytest.mark.parametrize("attribute,column,value", [
        ("presence", "scanPresence", "0"),
        ("createsDevice", "scanCreatesDevice", "0"),
        ("notificationMode", "scanNotificationMode", "quiet"),
    ])
    def test_supplied_value_is_kept(self, attribute, column, value):
        event = _event(**{attribute: value})
        assert _resolve_target_values("TST", column, [{"column": column}], event, set()) == [value]

    def test_not_supplied_text_field_is_left_alone(self):
        assert _resolve_target_values("TST", "scanName", [{"column": "scanName"}], _event(), set()) == ["null"]

    @pytest.mark.parametrize("attribute,column", [
        ("presence", "scanPresence"),
        ("createsDevice", "scanCreatesDevice"),
    ])
    def test_explicit_empty_string_is_not_defaulted(self, attribute, column):
        """"" is never produced by the real ScanFields API for these two
        (_serialize_scan_field only ever writes "1"/"0"/"null") - this
        simulates a malformed/hand-written result line. It must fail the
        CHECK and drop the row, not be silently rescued into the
        most-permissive default (1), matching how an invalid legacy value
        already behaves and how _resolve_dedicated_vs_legacy_value already
        treats "" as supplied (not unset) on the dedicated side."""
        event = _event(**{attribute: ""})
        assert _resolve_target_values("TST", column, [{"column": column}], event, set()) == [""]


NEW_FLAG_COLUMNS = [
    ("favorite", "scanFavorite"),
    ("staticIP", "scanStaticIP"),
    ("isNew", "scanIsNew"),
    ("isArchived", "scanIsArchived"),
]


@pytest.mark.parametrize("attribute,column", NEW_FLAG_COLUMNS)
class TestNewDeviceFlagValues:
    """The four new-device flag columns are nullable, with no default to substitute.

    A not-supplied value must reach the INSERT as SQL NULL (meaning "use the
    NEWDEV_* setting"), never the text "null", which fails the column's CHECK
    and makes "INSERT OR IGNORE" drop the whole row. Unlike the import-behavior
    columns, "" counts as not supplied too: there is no legacy semantics to
    preserve for a column that did not exist before.
    """

    def _resolve(self, attribute, column, value):
        event = _event(**{attribute: value})
        return _resolve_target_values("TST", column, [{"column": column}], event, set())

    @pytest.mark.parametrize("not_supplied", ["null", ""])
    def test_not_supplied_value_becomes_sql_null(self, attribute, column, not_supplied):
        assert self._resolve(attribute, column, not_supplied) == [None]

    @pytest.mark.parametrize("value", ["1", "0"])
    def test_supplied_value_is_kept(self, attribute, column, value):
        assert self._resolve(attribute, column, value) == [value]

    def test_dedicated_and_legacy_conflict_still_resolves_to_one_value(self, attribute, column):
        legacy = {"column": "helpVal1", "mapped_to_column": column}
        event = _event(**{attribute: "null"}, helpVal1="1")
        assert _resolve_target_values("TST", column, [legacy, {"column": column}], event, set()) == ["1"]


class TestLegacyImportBehaviorMapping:
    """An import-behavior column fed only by a legacy helpVal slot keeps its pre-ScanFields semantics.

    An empty or "null" legacy value is not a "not supplied" signal there: it must
    reach the INSERT unchanged so the column's CHECK rejects the row, instead of
    silently granting device creation or live presence.
    """

    @pytest.mark.parametrize("column", ["scanPresence", "scanCreatesDevice", "scanNotificationMode"])
    @pytest.mark.parametrize("legacy_value", ["", "null"])
    def test_empty_legacy_value_is_not_defaulted(self, column, legacy_value):
        definition = {"column": "helpVal1", "mapped_to_column": column}
        event = _event(helpVal1=legacy_value)
        assert _resolve_target_values("TST", column, [definition], event, set()) == [legacy_value]

    @pytest.mark.parametrize("column,value", [("scanPresence", "0"), ("scanCreatesDevice", "1")])
    def test_explicit_legacy_value_is_kept(self, column, value):
        definition = {"column": "helpVal1", "mapped_to_column": column}
        event = _event(helpVal1=value)
        assert _resolve_target_values("TST", column, [definition], event, set()) == [value]

    def test_static_mapped_value_is_kept(self):
        definition = {"column": "helpVal1", "mapped_to_column": "scanPresence", "mapped_to_column_data": {"value": 0}}
        event = _event(helpVal1="null")
        assert _resolve_target_values("TST", "scanPresence", [definition], event, set()) == ["null", 0]


class TestDedicatedVersusLegacy:
    LEGACY = {"column": "watchedValue1", "mapped_to_column": "scanName"}
    DEDICATED = {"column": "scanName"}

    def test_dedicated_value_wins_when_supplied(self):
        event = _event(name="dedicated-name")
        result = _resolve_target_values("TST", "scanName", [self.LEGACY, self.DEDICATED], event, set())
        assert result == ["dedicated-name"]

    def test_legacy_value_used_when_dedicated_not_supplied(self):
        result = _resolve_target_values("TST", "scanName", [self.LEGACY, self.DEDICATED], _event(), set())
        assert result == ["legacy-name"]

    def test_conflict_warns_once_per_plugin_and_target(self):
        warned = set()
        event = _event(name="dedicated-name")
        _resolve_target_values("TST", "scanName", [self.LEGACY, self.DEDICATED], event, warned)
        _resolve_target_values("TST", "scanName", [self.LEGACY, self.DEDICATED], event, warned)
        assert warned == {("TST", "scanName")}
