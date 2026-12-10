"""
Regression test for plugin_param's `timeoutMultiplier` handling
(server/plugin.py) with an array-type setting.

get_setting() returns the setting's raw stored value, which
setting_value_to_python_type() (server/helper.py) itself proves is a
string for array-type settings - its own array branch does
`if isinstance(set_value, str): value = json.loads(...)`. plugin_param's
own `paramValuesCount = len(setVal)` skipped that parsing step and took
len() of the raw string directly, counting characters instead of list
elements - inflating the outer RUN_TIMEOUT multiplier by roughly the
average length of one list entry (e.g. 35x instead of 2x for two
subnet/interface strings), confirmed against a real multi-subnet
SCAN_SUBNETS value.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "server"))

from unittest.mock import patch  # noqa: E402

from plugin import plugin_param  # noqa: E402

SETTING_PARAM = {
    "name": "subnets",
    "type": "setting",
    "value": "SCAN_SUBNETS",
    "timeoutMultiplier": True,
}


def _setting(set_value):
    return {
        "setValue": set_value,
        "setType": '{"dataType": "array", "elements": [{"elementType": "select", "elementOptions": [], "transformers": []}]}',
    }


def test_array_setting_param_count_matches_actual_element_count():
    """Two subnets stored as the raw string get_setting() actually returns
    must count as 2, not as the string's character length."""
    raw = "['192.168.1.0/24 --interface=eth1', '192.168.2.0/24 --interface=eth2']"

    with patch("plugin.get_setting", return_value=_setting(raw)):
        param = plugin_param(SETTING_PARAM, {}, None)

    assert param.paramValuesCount == 2
    assert param.resolved == "192.168.1.0/24 --interface=eth1,192.168.2.0/24 --interface=eth2"


def test_array_setting_param_count_handles_an_already_parsed_list():
    """Regression guard: if get_setting() is ever changed to return an
    already-parsed list instead of its string representation, counting
    must still work correctly."""
    with patch("plugin.get_setting", return_value=_setting(["eth0", "eth1", "eth2"])):
        param = plugin_param(SETTING_PARAM, {}, None)

    assert param.paramValuesCount == 3


def test_single_subnet_param_count_is_one():
    """Regression guard: the common single-subnet case must still count as 1."""
    raw = "['192.168.1.0/24 --interface=eth1']"

    with patch("plugin.get_setting", return_value=_setting(raw)):
        param = plugin_param(SETTING_PARAM, {}, None)

    assert param.paramValuesCount == 1
