"""Exercise the excessive-capabilities audit's hex-to-decimal conversion.

Companion to test_capabilities_audit.py (#1601): that fix addressed
10-capabilities-audit.sh specifically; this locks in the same conversion
technique applied to 90-excessive-capabilities.sh. The existing
test_container_environment.py::test_excessive_capabilities_warning only
exercises Docker's default capability set (which already includes SETFCAP,
bit 31) plus extras - it never isolates the exact-allowed-set case, which is
the one where the conversion result (not just its sign) actually matters.
"""

import subprocess
from pathlib import Path

import pytest


AUDIT = Path(__file__).resolve().parents[2] / "install/production-filesystem/entrypoint.d/90-excessive-capabilities.sh"
ALLOWED = ("CHOWN", "SETGID", "SETUID", "NET_BIND_SERVICE", "NET_ADMIN", "NET_RAW")


def _run(caps):
    return subprocess.run(
        ["docker", "run", "--rm", "-i", "--cap-drop=ALL", *[f"--cap-add={cap}" for cap in caps],
         "alpine:3.24", "sh"],
        input=AUDIT.read_text(), capture_output=True, text=True, check=True, timeout=60,
    )


@pytest.mark.docker
def test_exact_allowed_set_is_not_flagged():
    """Only the 6 required capabilities, nothing else: no warning."""
    result = _run(ALLOWED)
    assert "Excessive capabilities detected" not in result.stdout


@pytest.mark.docker
def test_setfcap_beyond_allowed_set_is_flagged():
    """SETFCAP (bit 31) - the bit that triggered the awk overflow bug in
    10-capabilities-audit.sh - is itself outside the allowed set and must
    still be flagged here."""
    result = _run((*ALLOWED, "SETFCAP"))
    assert "Excessive capabilities detected" in result.stdout


@pytest.mark.docker
def test_empty_bounding_set_is_not_flagged():
    """Nothing granted at all: no excessive bits, no warning, no crash."""
    result = _run(())
    assert "Excessive capabilities detected" not in result.stdout
