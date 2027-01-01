"""
NetAlertX Installer API Directory Tests

The repository tracks api as a symlink to /tmp/api. Fresh bare-metal installs
clone that symlink before /tmp/api exists, so the installer must create the
symlink target before creating the directory tree.

License: GNU GPLv3
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]

API_DIR_SETUP_BLOCKS = {
    "install/proxmox/proxmox-install-netalertx.sh": (
        "Creating log api folders if they don't exist",
        "Mounting log and api folders as tmpfs",
    ),
    "install/ubuntu24/install.sh": (
        "Creating log and api folders if they don't exist",
        "Mounting log and api folders as tmpfs",
    ),
}


def extract_api_dir_setup_block(script_path, start_marker, end_marker):
    """Return the script lines that prepare the log and api directories."""
    script_lines = script_path.read_text().splitlines()
    start = next(i for i, line in enumerate(script_lines) if start_marker in line)
    end = next(i for i, line in enumerate(script_lines) if end_marker in line and i > start)
    return "\n".join(script_lines[start:end])


@pytest.mark.parametrize("script_relpath", sorted(API_DIR_SETUP_BLOCKS))
def test_installer_creates_dangling_api_symlink_target(tmp_path, script_relpath):
    """A fresh clone has a dangling api symlink; the directory setup must create its target."""
    script_path = REPO_ROOT / script_relpath
    start_marker, end_marker = API_DIR_SETUP_BLOCKS[script_relpath]
    block = extract_api_dir_setup_block(script_path, start_marker, end_marker)

    api_target = tmp_path / "tmp" / "api"
    api_link = tmp_path / "api"
    api_link.symlink_to(api_target)
    assert api_link.is_symlink() and not api_target.exists()

    result = subprocess.run(
        ["bash", "-euo", "pipefail", "-c", f'INSTALL_DIR="{tmp_path}"\n{block}'],
        capture_output=True,
        text=True,
        timeout=60,
    )

    assert result.returncode == 0, result.stderr
    assert api_link.is_symlink()
    assert api_target.is_dir()
    assert (tmp_path / "log").is_dir()


@pytest.mark.parametrize("script_relpath", sorted(API_DIR_SETUP_BLOCKS))
def test_installer_creates_plain_api_directory(tmp_path, script_relpath):
    """When api is a regular directory path, the directory setup creates it as before."""
    script_path = REPO_ROOT / script_relpath
    start_marker, end_marker = API_DIR_SETUP_BLOCKS[script_relpath]
    block = extract_api_dir_setup_block(script_path, start_marker, end_marker)

    api_dir = tmp_path / "api"
    assert not api_dir.exists()

    result = subprocess.run(
        ["bash", "-euo", "pipefail", "-c", f'INSTALL_DIR="{tmp_path}"\n{block}'],
        capture_output=True,
        text=True,
        timeout=60,
    )

    assert result.returncode == 0, result.stderr
    assert api_dir.is_dir() and not api_dir.is_symlink()
    assert (tmp_path / "log").is_dir()
