"""
Regression guard: security.php's cookie-bridge branch (the one that trusts
GET /api/auth/session to decide this PHP session should become
authenticated) must regenerate the PHP session ID before elevating
privilege, or an attacker who fixed the victim's PHPSESSID before the
bridge ran inherits the now-authenticated session (CWE-384).

This checks the static source for the fix's actual shape rather than
executing it - not because no PHP binary is available (php83 is,
confirmed live elsewhere in test/backend/, e.g.
test_app_conf_string_escaping.py), but because security.php requires a
full request context (session, DB, its own auth checks) that's heavier
to stand up than this fixation-specific control-flow check needs.
"""

from __future__ import annotations

import re
from pathlib import Path

SECURITY_PHP = Path(__file__).resolve().parents[2] / "front/php/templates/security.php"


def _strip_php_comments(text: str) -> str:
    """Remove PHP ``//``/``#`` line comments and ``/* */`` block comments from
    *text*, respecting single/double-quoted string literals - this block
    itself contains a ``"http://127.0.0.1:..."`` literal, and a naive
    from-// strip would wrongly treat that as a comment start. Without this,
    a call commented out as ``// session_regenerate_id(true);`` still
    satisfies a plain substring check, so the test can't actually tell "the
    call runs" from "the call is disabled".
    """
    result = []
    i, n = 0, len(text)
    in_string: str | None = None
    while i < n:
        ch = text[i]
        if in_string:
            result.append(ch)
            if ch == "\\" and i + 1 < n:
                result.append(text[i + 1])
                i += 2
                continue
            if ch == in_string:
                in_string = None
            i += 1
            continue
        if ch in ("'", '"'):
            in_string = ch
            result.append(ch)
            i += 1
            continue
        if text.startswith("//", i) or ch == "#":
            newline = text.find("\n", i)
            if newline == -1:
                break
            i = newline
            continue
        if text.startswith("/*", i):
            end = text.find("*/", i + 2)
            if end == -1:
                break
            i = end + 2
            continue
        result.append(ch)
        i += 1
    return "".join(result)


def _bridge_block_text() -> str:
    text = SECURITY_PHP.read_text()
    match = re.search(
        r"if \(is_array\(\$session_resp\) && \(\$session_resp\['authenticated'\] \?\? false\) === true\) \{(.*?)\n    \}",
        text,
        re.DOTALL,
    )
    assert match is not None, "security.php's cookie-bridge success branch was not found - has it moved or been renamed?"
    return _strip_php_comments(match.group(1))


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
    failure_path = _strip_php_comments(text[bridge_start:success_branch_start])
    assert "session_regenerate_id(" not in failure_path
    assert "session_regenerate_id(" in bridge_block


def test_comment_stripper_does_not_treat_a_commented_out_call_as_real():
    """The exact failure mode a plain substring check has: replacing the real
    call with a comment must make the check fail, not keep passing."""
    disabled = _strip_php_comments("""
            // session_regenerate_id(true);
            $_SESSION['login'] = 1;
    """)
    assert "session_regenerate_id(" not in disabled


def test_comment_stripper_preserves_a_url_literal_containing_slash_slash():
    """The real bridge block's own "http://127.0.0.1:..." string must survive
    stripping unchanged - // inside a string literal is not a comment."""
    source = '$session_check_url = "http://127.0.0.1:{$graphql_port}/api/auth/session";'
    assert _strip_php_comments(source) == source


def test_comment_stripper_still_finds_a_real_uncommented_call():
    """The positive control for the two tests above - a real, un-commented
    call must still be detected after stripping."""
    enabled = _strip_php_comments("""
            session_regenerate_id(true);
            $_SESSION['login'] = 1;
    """)
    assert "session_regenerate_id(" in enabled
