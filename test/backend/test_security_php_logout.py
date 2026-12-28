"""
Regression guard for security.php's logout handler clearing both of this
app's cookies - COOKIE_SAVE_LOGIN_NAME and the new UI's netalertx_session.

No PHP binary exists in this devcontainer image (confirmed, same
constraint as test_save_settings_reload_wait_tracks_cors_origins_change),
so this checks the static source for the fix's actual shape rather than
executing it - a static assertion on the handler's control flow, not a
substitute for a real PHP-interpreter test.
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


def test_logout_requires_a_valid_csrf_token_before_destroying_the_session():
    """Logout is reachable via a plain GET link (header.php's own Sign Out
    button), not a POST form, so requireCsrfToken() (which only reads
    $_POST) doesn't apply here directly - but the handler still must check
    some per-session CSRF token before calling session_destroy(), or a
    cross-site GET (e.g. an <img> tag on an attacker's page) silently logs
    the victim out (CWE-352). The check must run before session_destroy(),
    not after - checking afterward would compare against a token that no
    longer exists.
    """
    text = SECURITY_PHP.read_text()
    logout_if_pos = text.index("$_REQUEST['action'] == 'logout'")
    destroy_pos = text.index("session_destroy();", logout_if_pos)
    between = text[logout_if_pos:destroy_pos]
    assert re.search(r"hash_equals\(\s*getCsrfToken\(\)", between), (
        "no CSRF-token check (hash_equals(getCsrfToken(), ...)) found "
        "between the logout action check and session_destroy() - a "
        "cross-site GET can log the victim out with no token at all"
    )


def test_logout_also_accepts_the_ui_csrf_header_newui_sends_instead():
    """newui/'s dual-logout fetch() has no way to obtain the PHP-session
    csrf_token (never exposed outside rendered PHP pages) - it sends the
    same X-NetAlertX-UI header server/auth/session.py's own cookie-auth
    CSRF check already accepts instead. Without this, App.tsx's legacy
    logout call would always get the same 403 as a forged cross-site
    request, breaking the real dual-logout flow for every newui/ sign-out.
    """
    block = _logout_block_text()
    assert "X-NetAlertX-UI" in block, (
        "logout's CSRF check only accepts the PHP csrf_token query param - "
        "newui/'s own fetch() call has no way to supply one"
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
