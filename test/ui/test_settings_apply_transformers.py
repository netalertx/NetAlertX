"""Run the source-level settings_utils.js applyTransformers() regression."""

import shutil
import subprocess
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
NODE_TEST = Path(__file__).with_suffix(".cjs")


def test_settings_apply_transformers_regression():
    """Exercise real applyTransformers() from settings_utils.js through a Node VM."""
    node = shutil.which("node")
    assert node is not None, "Node.js is required for the settings applyTransformers regression"

    result = subprocess.run(
        [node, str(NODE_TEST)],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert result.returncode == 0, f"Node regression failed:\n{result.stdout}\n{result.stderr}"
