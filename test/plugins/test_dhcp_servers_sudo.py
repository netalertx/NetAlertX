"""
Regression guard for server/plugins/dhcp_servers/script.py's nmap invocation.

nmap already has cap_net_raw,cap_net_admin+eip via setcap in the image (same
as arp-scan, nbtscan, etc.) - it doesn't need sudo. Prefixing the command
with sudo makes nmap sudo's child, not this script's direct child, so a
subprocess timeout only kills sudo and leaves nmap orphaned holding the
output pipe open (the same bug pattern fixed in NMAPDEV's own scanner
invocation). sudo can also simply refuse to run at all in some environments
(e.g. a data directory on a filesystem that doesn't preserve Unix
permissions, making /etc/sudoers appear world-writable) for reasons that
have nothing to do with NetAlertX.
"""

import ast
import re

from pathlib import Path


def test_nmap_args_do_not_use_sudo():
    """Verify dhcp_servers/script.py's nmapArgs list invokes nmap directly,
    with no sudo prefix, so nmap stays the subprocess's direct child."""
    source = Path(__file__).resolve().parents[2] / "server" / "plugins" / "dhcp_servers" / "script.py"
    content = source.read_text()

    match = re.search(r"nmapArgs\s*=\s*(\[[^\]]*\])", content)
    assert match, "could not find the nmapArgs list in dhcp_servers/script.py"

    nmap_args = ast.literal_eval(match.group(1))
    assert "sudo" not in nmap_args, f"nmapArgs still invokes sudo: {nmap_args}"
    assert nmap_args[0] == "nmap", f"nmap should be the direct child process, got: {nmap_args}"
