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


def _source() -> str:
    """Return query_config.php's source with comments stripped."""
    return _strip_php_comments(QUERY_CONFIG_PHP.read_text(encoding="utf-8"))


def test_auth_session_secret_is_blocked_from_the_generic_config_reader():
    """A request for auth_session_secret must be rejected, not served."""
    text = _source()
    assert "auth_session_secret" in text, "the blocklist must name the session-signing secret file"
    assert re.search(r"in_array\s*\(\s*\$requestedFile\s*,\s*\$blockedConfigFiles", text), (
        "the blocked-filename check must compare against the basename()'d request, "
        "not the raw (possibly path-prefixed) $file parameter"
    )


def test_blocklist_check_runs_before_the_file_is_read():
    """The blocklist rejection must happen before file_exists()/is_readable() -
    a check placed after the read would be dead code."""
    text = _source()
    blocklist_pos = text.find("blockedConfigFiles")
    read_pos = text.find("file_exists($filePath)")
    assert blocklist_pos != -1 and read_pos != -1
    assert blocklist_pos < read_pos, "the blocklist check must run before the file is read"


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
    assert not re.search(r"in_array\s*\(\s*\$requestedFile\s*,\s*\$blockedConfigFiles", disabled)
