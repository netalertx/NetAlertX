"""
Regression guard: security.php's cookie-bridge branch (the one that trusts
GET /api/auth/session to decide this PHP session should become
authenticated) must regenerate the PHP session ID before elevating
privilege, or an attacker who fixed the victim's PHPSESSID before the
bridge ran inherits the now-authenticated session (CWE-384).

No PHP binary exists in this devcontainer image (same constraint as
test_security_php_logout.py), so this checks the static source for the
fix's actual shape rather than executing it.
"""

from __future__ import annotations

import re
from pathlib import Path

SECURITY_PHP = Path(__file__).resolve().parents[2] / "front/php/templates/security.php"


def _bridge_block_text() -> str:
    text = SECURITY_PHP.read_text()
    match = re.search(
        r"if \(is_array\(\$session_resp\) && \(\$session_resp\['authenticated'\] \?\? false\) === true\) \{(.*?)\n    \}",
        text,
        re.DOTALL,
    )
    assert match is not None, "security.php's cookie-bridge success branch was not found - has it moved or been renamed?"
    return match.group(1)


def test_bridge_regenerates_the_session_id_before_elevating_privilege():
    """A fixed/pre-known PHPSESSID must not survive the unauthenticated ->
    authenticated transition, or an attacker holding that same ID inherits
    the session the moment the real visitor authenticates via the bridge.
    """
    block = _bridge_block_text()
    assert "session_regenerate_id(" in block, (
        "the cookie-bridge branch sets $_SESSION['login'] = 1 with no "
        "session_regenerate_id() call first - a session ID fixed before "
        "this point stays valid after authentication (session fixation)"
    )


def test_session_regenerate_id_runs_before_the_login_flag_is_set():
    """Regenerating after the flag is already set still leaves a window
    where a concurrent request on the old (fixed) ID could observe
    login=1 under the old session file.
    """
    block = _bridge_block_text()
    regen_pos = block.index("session_regenerate_id(")
    login_pos = block.index("$_SESSION['login'] = 1")
    assert regen_pos < login_pos


def test_unauthenticated_path_never_calls_session_regenerate_id():
    """Only the successful-authentication branch may regenerate the ID -
    an ordinary unauthenticated/failed check must leave the session alone."""
    text = SECURITY_PHP.read_text()
    bridge_start = text.index("$session_check_url")
    bridge_block = _bridge_block_text()
    # Slice from the start of the bridge mechanism up to (not including) the
    # success branch, to isolate the failure-path text.
    success_branch_start = text.index("if (is_array($session_resp)")
    failure_path = text[bridge_start:success_branch_start]
    assert "session_regenerate_id(" not in failure_path
    assert "session_regenerate_id(" in bridge_block
