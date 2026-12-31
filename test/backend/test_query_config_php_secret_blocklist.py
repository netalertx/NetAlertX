"""
Regression guard: query_config.php serves any readable file by name from
$NETALERTX_CONFIG to any authenticated caller (Bearer token or session
cookie) - the same directory server/auth/session.py stores
auth_session_secret in. Without an explicit blocklist, an attacker who only
has (or has stolen) API_TOKEN can fetch
query_config.php?file=auth_session_secret&download=true and recover the raw
HMAC key that signs every browser session cookie, then forge admin sessions
that keep validating after API_TOKEN is rotated, since session validation
never consults API_TOKEN at all.

query_config.php unconditionally requires security.php/init.php (DB/session
bootstrap) at the top, so this checks the static source for the blocklist's
actual shape - same approach as the other front/php/templates security
regression tests in this directory, for the same reason (no lightweight way
to exercise this file's request handling in isolation).
"""

from __future__ import annotations

import re
from pathlib import Path

from test_security_php_session_fixation import _strip_php_comments

QUERY_CONFIG_PHP = Path(__file__).resolve().parents[2] / "front/php/server/query_config.php"

_GUARD_PATTERN = re.compile(
    r"if\s*\(\s*in_array\s*\(\s*\$requestedFile\s*,\s*\$blockedConfigFiles[^)]*\)\s*\)\s*\{(.*?)\}",
    re.DOTALL,
)


def _source() -> str:
    """Return query_config.php's source with comments stripped."""
    return _strip_php_comments(QUERY_CONFIG_PHP.read_text(encoding="utf-8"))


def _guard_block(text: str) -> str:
    """Return the blocklist `if (in_array(...))` statement's body, or '' if not found."""
    match = _GUARD_PATTERN.search(text)
    return match.group(1) if match else ""


def test_auth_session_secret_is_blocked_from_the_generic_config_reader():
    """A request for auth_session_secret must be rejected, not served."""
    text = _source()
    assert "auth_session_secret" in text, "the blocklist must name the session-signing secret file"
    assert _GUARD_PATTERN.search(text), (
        "the blocked-filename check must compare against the basename()'d request, "
        "not the raw (possibly path-prefixed) $file parameter"
    )


def test_guard_sends_a_rejection_response_and_terminates():
    """The guard's body must actually reject the request (403) and stop
    execution - a guard that falls through would still reach the file read
    below it and could leak the file's content appended after the error
    JSON."""
    block = _guard_block(_source())
    assert block, "the blocklist guard was not found"
    assert "http_response_code(403)" in block, "the guard must reject with 403"
    assert re.search(r"\bexit\b", block), "the guard must terminate the request, not fall through to the file read"


def test_blocklist_check_runs_before_the_file_is_read():
    """The blocklist rejection must happen before file_exists()/is_readable() -
    a check placed after the read would be dead code."""
    text = _source()
    guard_match = _GUARD_PATTERN.search(text)
    read_pos = text.find("file_exists($filePath)")
    assert guard_match is not None and read_pos != -1
    assert guard_match.start() < read_pos, "the blocklist check must run before the file is read"


def test_a_commented_out_blocklist_check_fails_this_test():
    """Negative control: proves the test actually distinguishes a disabled
    check from an active one, instead of passing on any file that merely
    mentions the string "auth_session_secret" somewhere."""
    disabled = _strip_php_comments(
        """
        $blockedConfigFiles = ['auth_session_secret'];
        // if (in_array($requestedFile, $blockedConfigFiles, true)) {
        //     http_response_code(403);
        //     exit;
        // }
        """
    )
    assert not _GUARD_PATTERN.search(disabled)


def test_a_guard_missing_exit_fails_the_termination_check():
    """Negative control: a guard body that sets the 403 response but omits
    exit (so the request falls through to the file read) must fail
    test_guard_sends_a_rejection_response_and_terminates()'s own check."""
    no_exit = """
        if (in_array($requestedFile, $blockedConfigFiles, true)) {
            http_response_code(403);
            echo json_encode(["error" => "Access to this file is not permitted"]);
        }
        """
    block = _guard_block(no_exit)
    assert block, "the test fixture itself must match the guard pattern"
    assert not re.search(r"\bexit\b", block)


def test_a_guard_moved_after_the_read_fails_the_ordering_check():
    """Negative control: a guard physically relocated to after the
    file_exists()/is_readable() read must fail the ordering check, not just
    one textually near the $blockedConfigFiles declaration."""
    moved = """
        $blockedConfigFiles = ['auth_session_secret'];
        if (file_exists($filePath) && is_readable($filePath)) {
            echo file_get_contents($filePath);
        }
        if (in_array($requestedFile, $blockedConfigFiles, true)) {
            http_response_code(403);
            exit;
        }
        """
    guard_match = _GUARD_PATTERN.search(moved)
    read_pos = moved.find("file_exists($filePath)")
    assert guard_match is not None and read_pos != -1
    assert guard_match.start() > read_pos
