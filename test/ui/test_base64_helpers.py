"""Run the source-level common.js isBase64()/decodeIconHtml() regression."""

import shutil
import subprocess
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
NODE_TEST = Path(__file__).with_suffix(".cjs")


def test_base64_helpers_regression():
    """Exercise real isBase64()/decodeIconHtml() from common.js through a Node VM."""
    node = shutil.which("node")
    assert node is not None, "Node.js is required for the base64 helpers regression"

    result = subprocess.run(
        [node, str(NODE_TEST)],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert result.returncode == 0, f"Node regression failed:\n{result.stdout}\n{result.stderr}"
