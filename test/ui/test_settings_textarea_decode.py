"""Run the source-level settings_utils.js textarea escape-decode regression."""

import shutil
import subprocess
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
NODE_TEST = Path(__file__).with_suffix(".cjs")


def test_settings_textarea_decode_regression():
    """Exercise real decodeTextareaEscapes()/generateFormHtml() from settings_utils.js through a Node VM."""
    node = shutil.which("node")
    assert node is not None, "Node.js is required for the settings textarea decode regression"

    result = subprocess.run(
        [node, str(NODE_TEST)],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert result.returncode == 0, f"Node regression failed:\n{result.stdout}\n{result.stderr}"
