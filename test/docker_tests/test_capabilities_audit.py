"""Exercise the startup audit with Linux capability bounding sets."""

import subprocess
from pathlib import Path

import pytest


AUDIT = Path(__file__).resolve().parents[2] / "install/production-filesystem/entrypoint.d/10-capabilities-audit.sh"
REQUIRED = ("NET_RAW", "NET_ADMIN", "NET_BIND_SERVICE", "CHOWN", "SETGID", "SETUID")


@pytest.mark.docker
@pytest.mark.parametrize("missing", [None, *REQUIRED])
def test_capability_audit_with_setfcap(missing):
    """SETFCAP (bit 31) must not affect the audit of lower bits."""
    caps = [f"--cap-add={cap}" for cap in REQUIRED if cap != missing]
    result = subprocess.run(
        ["docker", "run", "--rm", "-i", "--cap-drop=ALL", "--cap-add=SETFCAP", *caps, "alpine:3.24", "sh"],
        input=AUDIT.read_text(), capture_output=True, text=True, check=True, timeout=60,
    )
    assert ("Python execution capabilities" in result.stdout) == (missing in ("NET_RAW", "NET_ADMIN"))
    assert ("NET_BIND_SERVICE missing" in result.stdout) == (missing == "NET_BIND_SERVICE")
    if missing in ("CHOWN", "SETGID", "SETUID"):
        assert f"Operational capabilities ({missing}) not granted" in result.stdout
    else:
        assert "Operational capabilities" not in result.stdout
