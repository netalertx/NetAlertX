"""Regression tests for parent network-node dropdown option normalization."""

import json
import re
import shutil
import subprocess
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
NEWDEV_CONFIG = ROOT / "server/plugins/newdev_template/config.json"
COMMON_JS = ROOT / "front/js/common.js"
SETTINGS_UTILS = ROOT / "front/js/settings_utils.js"

sys.path.insert(0, str(ROOT / "test"))

from db_test_helpers import insert_device_from_dict, make_db, make_device_dict  # noqa: E402


def _parent_options_sql():
    """Return the production SQL that populates the Parent Node dropdown."""
    config = json.loads(NEWDEV_CONFIG.read_text())
    setting = next(s for s in config["settings"] if s.get("function") == "devParentMAC")
    return next(p["value"] for p in setting["options_params"] if p["name"] == "value")


def _parent_mac_element_options():
    """Return the production element options for the Parent Node dropdown."""
    config = json.loads(NEWDEV_CONFIG.read_text())
    setting = next(s for s in config["settings"] if s.get("function") == "devParentMAC")
    return setting["type"]["elements"][0].get("elementOptions", [])


def _legacy_internet_root_options():
    """Return dropdown rows produced for a legacy mixed-case Internet root."""
    conn = make_db()
    conn.execute(
        "INSERT INTO Settings (setKey, setValue) VALUES (?, ?)",
        ("NETWORK_DEVICE_TYPES", "internet router"),
    )
    insert_device_from_dict(
        conn,
        make_device_dict("Internet", devName="Internet", devType="Internet"),
    )
    insert_device_from_dict(
        conn,
        make_device_dict("aa:bb:cc:dd:ee:01", devName="Router", devType="Router"),
    )
    rows = [dict(row) for row in conn.execute(_parent_options_sql())]
    conn.close()
    return rows


def _generate_select_html(option_ids, selected_value, element_options=None, set_key="TEST_select"):
    """Render a select through the production form renderer and option generator."""
    node = shutil.which("node")
    assert node is not None, "Node.js is required for the dropdown source regression"

    script = r"""
        const fs = require('node:fs');
        const vm = require('node:vm');
        const commonSourcePath = process.argv[1];
        const sourcePath = process.argv[2];
        const payload = JSON.parse(fs.readFileSync(0, 'utf8'));
        let captured = '';
        const jq = {
          on: () => jq,
          ready: () => jq,
          click: () => jq,
          change: () => jq,
          each: () => jq,
          attr: () => '',
          val: () => '',
          text: () => '',
          html: () => '',
          append: () => jq,
          addClass: () => jq,
          removeClass: () => jq,
          hide: () => jq,
          show: () => jq,
          prop: () => jq,
          find: () => jq,
          closest: () => jq,
          replaceWith: html => { captured = html; },
          length: 0,
        };
        function $(target) {
          return jq;
        }
        const context = {
          console,
          setTimeout: () => 0,
          setInterval: () => 0,
          window: { addEventListener: () => 0 },
          document: {
            addEventListener: () => 0,
            createElement: () => ({}),
            head: { appendChild: () => 0 },
          },
          navigator: {},
          location: {},
          $,
          encodeSpecialChars: value => value,
          getString: key => key,
          getSetting: () => '',
          getSettingOptions: () => [],
          CryptoJS: {},
          btoa: value => Buffer.from(value).toString('base64'),
          atob: value => Buffer.from(value, 'base64').toString(),
          renderList: (options, processDataCallback, valuesArray, placeholder, targetField, transformers) => {
            processDataCallback(options, valuesArray, targetField, transformers, placeholder);
          },
        };
        vm.createContext(context);
        vm.runInContext(fs.readFileSync(commonSourcePath, 'utf8'), context, { filename: commonSourcePath });
        vm.runInContext(fs.readFileSync(sourcePath, 'utf8'), context, { filename: sourcePath });
        const setting = {
          setKey: payload.setKey,
          setValue: '',
          setEvents: [],
          setType: JSON.stringify({
            dataType: 'string',
            elements: [{
              elementType: 'select',
              elementOptions: payload.elementOptions,
              transformers: [],
            }],
          }),
        };
        context.generateFormHtml([], setting, payload.selectedValue, payload.optionIds, null, false);
        process.stdout.write(captured);
    """
    result = subprocess.run(
        [node, "-e", script, str(COMMON_JS), str(SETTINGS_UTILS)],
        cwd=ROOT,
        input=json.dumps({
            "setKey": set_key,
            "optionIds": option_ids,
            "selectedValue": selected_value,
            "elementOptions": element_options or [],
        }),
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert result.returncode == 0, f"select renderer harness failed:\n{result.stdout}\n{result.stderr}"
    return result.stdout


def test_legacy_mixed_case_internet_root_is_preselected():
    """A lowercase API parent value matches the canonical lowercase Internet dropdown value."""
    option_ids = [row["id"] for row in _legacy_internet_root_options()]
    html = _generate_select_html(option_ids, "internet", _parent_mac_element_options())

    assert re.search(r'<option\b[^>]*value="internet"[^>]*\bselected\b', html), (
        "Parent Node dropdown must contain a selected lowercase internet option; "
        f"generated HTML was: {html}"
    )


def test_legacy_mixed_case_internet_setting_is_preselected():
    """A legacy mixed-case stored parent setting matches the lowercase Internet option."""
    option_ids = [row["id"] for row in _legacy_internet_root_options()]
    html = _generate_select_html(option_ids, "Internet", _parent_mac_element_options())

    assert re.search(r'<option\b[^>]*value="internet"[^>]*\bselected\b', html), (
        "Parent Node dropdown must pre-select the lowercase internet option for a legacy "
        f"mixed-case stored setting; generated HTML was: {html}"
    )


def test_non_mac_option_values_remain_case_sensitive():
    """Case-insensitive matching does not apply to arbitrary non-MAC option values."""
    html = _generate_select_html(
        ["CaseSensitive"],
        "casesensitive",
        [{"caseInsensitiveMacMatch": "true"}],
    )

    assert "selected" not in html


def test_internet_group_names_remain_case_sensitive_without_opt_in():
    """Distinct Internet and internet text groups do not both become selected."""
    html = _generate_select_html(["Internet", "internet"], "Internet", set_key="NEWDEV_devGroup")

    assert len(re.findall(r'<option\b[^>]*\bselected\b', html)) == 1, html
    assert re.search(r'<option\b[^>]*value="Internet"[^>]*\bselected\b', html)
    assert not re.search(r'<option\b[^>]*value="internet"[^>]*\bselected\b', html)
