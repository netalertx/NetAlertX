"""Regression tests for parent network-node dropdown option normalization."""

import json
import re
import shutil
import sqlite3
import subprocess
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
NEWDEV_CONFIG = ROOT / "server/plugins/newdev_template/config.json"
SETTINGS_UTILS = ROOT / "front/js/settings_utils.js"


def _parent_options_sql():
    """Return the production SQL that populates the Parent Node dropdown."""
    config = json.loads(NEWDEV_CONFIG.read_text())
    setting = next(s for s in config["settings"] if s.get("function") == "devParentMAC")
    return next(p["value"] for p in setting["options_params"] if p["name"] == "value")


def _legacy_internet_root_options():
    """Return dropdown rows produced for a legacy mixed-case Internet root."""
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.execute("""
        CREATE TABLE Devices (
            devName TEXT,
            devMac TEXT,
            devIsArchived INTEGER,
            devType TEXT
        )
    """)
    conn.execute("""
        CREATE TABLE Settings (
            setKey TEXT,
            setValue TEXT
        )
    """)
    conn.execute(
        "INSERT INTO Settings (setKey, setValue) VALUES (?, ?)",
        ("NETWORK_DEVICE_TYPES", "internet router"),
    )
    conn.execute(
        "INSERT INTO Devices (devName, devMac, devIsArchived, devType) VALUES (?, ?, ?, ?)",
        ("Internet", "Internet", 0, "Internet"),
    )
    conn.execute(
        "INSERT INTO Devices (devName, devMac, devIsArchived, devType) VALUES (?, ?, ?, ?)",
        ("Router", "aa:bb:cc:dd:ee:01", 0, "Router"),
    )
    rows = [dict(row) for row in conn.execute(_parent_options_sql())]
    conn.close()
    return rows


def _generate_options_html(options):
    """Render rows with the production generateOptions() JavaScript function."""
    node = shutil.which("node")
    assert node is not None, "Node.js is required for the dropdown source regression"

    script = r"""
        const fs = require('node:fs');
        const vm = require('node:vm');
        const sourcePath = process.argv[1];
        const options = JSON.parse(fs.readFileSync(0, 'utf8'));
        let captured = '';
        function $(target) {
          return { replaceWith: html => { captured = html; } };
        }
        const context = {
          console,
          setTimeout: () => 0,
          $,
          encodeSpecialChars: value => value,
          getString: key => key,
          getSetting: () => '',
          CryptoJS: {},
          btoa: value => Buffer.from(value).toString('base64'),
        };
        vm.createContext(context);
        vm.runInContext(fs.readFileSync(sourcePath, 'utf8'), context, { filename: sourcePath });
        context.generateOptions(options, ['internet'], null, [], 'placeholder');
        process.stdout.write(captured);
    """
    result = subprocess.run(
        [node, "-e", script, str(SETTINGS_UTILS)],
        cwd=ROOT,
        input=json.dumps(options),
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert result.returncode == 0, f"generateOptions harness failed:\n{result.stdout}\n{result.stderr}"
    return result.stdout


def test_legacy_mixed_case_internet_root_is_preselected():
    """A lowercase API parent value matches the canonical lowercase Internet dropdown value."""
    options = _legacy_internet_root_options()
    html = _generate_options_html(options)

    assert re.search(r'<option\b[^>]*value="internet"[^>]*\bselected\b', html), (
        "Parent Node dropdown must contain a selected lowercase internet option; "
        f"generated HTML was: {html}"
    )
