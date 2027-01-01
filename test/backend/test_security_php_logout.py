"""
Regression guard for security.php's logout handler clearing both of this
app's cookies - COOKIE_SAVE_LOGIN_NAME and the new UI's netalertx_session.

This checks the static source for the fix's actual shape rather than
executing it - a static assertion on the handler's control flow, not a
substitute for a real PHP-interpreter test. Not because no PHP binary is
available (php83 is, confirmed live elsewhere in test/backend/, e.g.
test_app_conf_string_escaping.py) - security.php requires a full request
context (session, DB, security.php's own auth checks) that's heavier to
stand up than this logout-specific control-flow check needs.
"""

from __future__ import annotations

import re
from pathlib import Path

SECURITY_PHP = Path(__file__).resolve().parents[2] / "front/php/templates/security.php"


def _logout_block_text() -> str:
    text = SECURITY_PHP.read_text()
    match = re.search(
        r"if \(!empty\(\$_REQUEST\['action'\]\) && \$_REQUEST\['action'\] == 'logout'\) \{(.*?)\n\}",
        text,
        re.DOTALL,
    )
    assert match is not None, "security.php's logout handler block was not found - has it moved or been renamed?"
    return match.group(1)


def test_logout_clears_the_new_ui_session_cookie_too():
    """A browser that ever signed in through the new UI still holds
    netalertx_session (up to 24h) - without clearing it here too, the
    cookie bridge a few lines below silently re-establishes a PHP login on
    the very next page load, so this logout would not survive a reload.
    """
    block = _logout_block_text()
    assert "setcookie(COOKIE_SAVE_LOGIN_NAME," in block
    assert "setcookie(NEWUI_SESSION_COOKIE_NAME," in block, (
        "logout only clears COOKIE_SAVE_LOGIN_NAME - a netalertx_session "
        "cookie from a new-UI login survives logout and gets silently "
        "re-accepted by the cookie bridge on the next page load"
    )


def test_both_cleared_cookies_use_identical_attributes():
    """A Path/Secure/SameSite mismatch silently fails to clear a cookie in
    some browsers - both setcookie() calls in the logout block must use the
    same attribute shape (matching session.py's own
    _session_cookie_kwargs()).
    """
    block = _logout_block_text()
    calls = re.findall(r"setcookie\([A-Z_]+,\s*\"\",\s*\[(.*?)\]\)", block, re.DOTALL)
    assert len(calls) == 2, f"expected exactly 2 setcookie() calls in the logout block, found {len(calls)}"
    normalized = [re.sub(r"\s+", " ", call).strip() for call in calls]
    assert normalized[0] == normalized[1], (
        "the two cookie-clearing calls in logout use different attributes - "
        f"a mismatch silently fails to clear one of them in some browsers: {normalized}"
    )


def _logout_rejection_block() -> str:
    """The specific if-block that 403s/exits the logout handler, isolated
    from the rest of it - everything the two tests below need to verify
    lives inside this one block (the condition expression, the
    $hasValidToken/$uiHeader assignments feeding it, and the exit itself)."""
    block = _logout_block_text()
    match = re.search(r"if \(!\$hasValidToken && \$uiHeader === ''\) \{(.*?)\n    \}", block, re.DOTALL)
    assert match is not None, "logout's CSRF rejection if-block was not found - has its condition changed shape?"
    return block[:match.start()] + match.group(0)


def test_logout_requires_a_valid_csrf_token_before_destroying_the_session():
    """Logout is reachable via a plain GET link (header.php's own Sign Out
    button), not a POST form, so requireCsrfToken() (which only reads
    $_POST) doesn't apply here directly - but the handler still must check
    some per-session CSRF token before calling session_destroy(), or a
    cross-site GET (e.g. an <img> tag on an attacker's page) silently logs
    the victim out (CWE-352). This checks the actual control flow, not
    just that a hash_equals() call is textually present somewhere - the
    rejection block must assign $hasValidToken from both is_string() and
    hash_equals(getCsrfToken(), ...) (a token comparison call alone,
    disconnected from the if-condition, would do nothing), and the if-block
    that checks it must both 403 and exit, and must appear before
    session_destroy() - checking afterward would compare against a
    session token that no longer exists.
    """
    rejection_block = _logout_rejection_block()
    assert re.search(r"\$hasValidToken\s*=\s*is_string\(.*?\)\s*&&\s*hash_equals\(\s*getCsrfToken\(\)", rejection_block, re.DOTALL), (
        "$hasValidToken is not assigned from both is_string(...) and "
        "hash_equals(getCsrfToken(), ...) - a forged or malformed token "
        "could reach session_destroy() unchecked"
    )
    assert "http_response_code(403)" in rejection_block and "exit(" in rejection_block, (
        "the CSRF-rejection if-block doesn't actually halt the request "
        "(403 + exit) - checking the token without enforcing it is a no-op"
    )

    text = SECURITY_PHP.read_text()
    logout_if_pos = text.index("$_REQUEST['action'] == 'logout'")
    rejection_pos = text.index("if (!$hasValidToken && $uiHeader === '')", logout_if_pos)
    destroy_pos = text.index("session_destroy();", logout_if_pos)
    assert logout_if_pos < rejection_pos < destroy_pos, (
        "the CSRF rejection check must run before session_destroy(), not after"
    )


def test_logout_also_accepts_the_ui_csrf_header_newui_sends_instead():
    """newui/'s dual-logout fetch() has no way to obtain the PHP-session
    csrf_token (never exposed outside rendered PHP pages) - it sends the
    same X-NetAlertX-UI header server/auth/session.py's own cookie-auth
    CSRF check already accepts instead. Without this, App.tsx's legacy
    logout call would always get the same 403 as a forged cross-site
    request, breaking the real dual-logout flow for every newui/ sign-out.
    This checks the actual $uiHeader assignment and its use in the
    rejection condition, not just that the string "X-NetAlertX-UI" appears
    somewhere - a comment mentioning the header, with the real lookup
    deleted or replaced by a hardcoded empty string, would satisfy a plain
    substring check but accept nothing.
    """
    rejection_block = _logout_rejection_block()
    assert re.search(r"\$uiHeader\s*=\s*\$_SERVER\['HTTP_X_NETALERTX_UI'\]\s*\?\?\s*''", rejection_block), (
        "$uiHeader is not assigned from $_SERVER['HTTP_X_NETALERTX_UI'] - "
        "newui/'s own fetch() call (which can supply this header but has "
        "no way to obtain the PHP-session csrf_token) would always be "
        "rejected as if it were a forged cross-site request"
    )
    assert "$uiHeader === ''" in rejection_block, (
        "the rejection condition doesn't actually check $uiHeader - the "
        "lookup above would be dead code"
    )


def test_newui_session_cookie_name_constant_is_defined_before_the_logout_block():
    """NEWUI_SESSION_COOKIE_NAME must be defined before the logout handler
    uses it - PHP has no hoisting for define(), so an out-of-order define
    would be a fatal error the moment logout is actually hit.
    """
    text = SECURITY_PHP.read_text()
    define_pos = text.index("define('NEWUI_SESSION_COOKIE_NAME'")
    logout_pos = text.index("$_REQUEST['action'] == 'logout'")
    assert define_pos < logout_pos
