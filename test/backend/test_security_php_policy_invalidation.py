"""
Regression guard: a PHP session (`$_SESSION['login'] = 1`) must stop being
honored the moment the SETPWD_enable_password/LDAP_enabled protection
policy changes, not just stay valid for its own session lifetime regardless
of policy - otherwise enabling protection after an anonymous session was
already issued (via the Bearer branch, the Flask-session bridge, or a
direct password/LDAP login through front/index.php's login_user()) has no
effect on that already-authenticated visitor. This is the PHP-side half of
the same fix server/auth/session.py's create_session()/validate_session()
implement for the Flask session cookie.

No PHP binary exists in this devcontainer image (same constraint as
test_security_php_session_fixation.py/test_security_php_logout.py), so this
checks the static source for the fix's actual shape rather than executing
it.
"""

from __future__ import annotations

import re
from pathlib import Path

from test_security_php_session_fixation import _strip_php_comments

SECURITY_PHP = Path(__file__).resolve().parents[2] / "front/php/templates/security.php"
INDEX_PHP = Path(__file__).resolve().parents[2] / "front/index.php"


def _security_php_text() -> str:
    return SECURITY_PHP.read_text()


def _bearer_branch_block() -> str:
    """The Bearer-token branch's body (the first of the 3 sites that sets $_SESSION['login'] = 1)."""
    text = _security_php_text()
    match = re.search(
        r"if \(!empty\(\$api_token\) && \$authHeader === \$expectedToken\) \{(.*?)\} elseif",
        text,
        re.DOTALL,
    )
    assert match is not None, "security.php's Bearer-token branch was not found - has it moved or been renamed?"
    return _strip_php_comments(match.group(1))


def _bridge_success_block() -> str:
    """The Flask-session-bridge success branch's body (the second $_SESSION['login'] = 1 site)."""
    text = _security_php_text()
    match = re.search(
        r"if \(is_array\(\$session_resp\) && \(\$session_resp\['authenticated'\] \?\? false\) === true\) \{(.*?)\n        \}",
        text,
        re.DOTALL,
    )
    assert match is not None, "security.php's cookie-bridge success branch was not found - has it moved or been renamed?"
    return _strip_php_comments(match.group(1))


def _policy_check_block() -> str:
    """Text from the bridge-attempt's own start through (not including)
    $isLoggedIn's computation - where the policy-invalidation check must
    live, since every page reaches $isLoggedIn after this point."""
    text = _security_php_text()
    is_logged_in_pos = text.index("$isLoggedIn = isset($_SESSION['login'])")
    bridge_start = text.index("if (is_array($session_resp)")
    assert bridge_start < is_logged_in_pos
    return _strip_php_comments(text[bridge_start:is_logged_in_pos])


def _index_php_login_user_block() -> str:
    text = INDEX_PHP.read_text()
    match = re.search(r"function login_user\(\): void \{(.*?)\n\}", text, re.DOTALL)
    assert match is not None, "front/index.php's login_user() was not found - has it moved or been renamed?"
    return _strip_php_comments(match.group(1))


def test_bearer_branch_stamps_the_policy_fingerprint():
    """The Bearer-token branch must record the policy in effect at the
    moment it authenticates, not just set login=1 with nothing to compare
    against later."""
    block = _bearer_branch_block()
    assert "$_SESSION['login'] = 1" in block
    assert "$_SESSION['policy_fingerprint'] = $nax_WebProtection" in block


def test_bridge_branch_stamps_the_policy_fingerprint():
    """Same requirement for the Flask-session-bridge branch."""
    block = _bridge_success_block()
    assert "$_SESSION['login'] = 1" in block
    assert "$_SESSION['policy_fingerprint'] = $nax_WebProtection" in block


def test_login_user_stamps_the_policy_fingerprint():
    """Same requirement for a direct password/LDAP login through index.php."""
    block = _index_php_login_user_block()
    assert "$_SESSION['login'] = 1" in block
    assert "$_SESSION['policy_fingerprint'] = $nax_WebProtection" in block


def test_login_user_declares_nax_webprotection_as_global():
    """login_user() reads $nax_WebProtection (set at file scope in
    security.php, required before index.php's own logic runs) - without
    declaring it `global`, PHP would see an undefined local variable
    instead, stamping an empty/null fingerprint that could never
    legitimately match anything later."""
    text = INDEX_PHP.read_text()
    match = re.search(r"function login_user\(\): void \{\s*global ([^;]+);", text)
    assert match is not None, "login_user()'s global declaration was not found"
    assert "$nax_WebProtection" in match.group(1)


def test_policy_check_runs_before_isloggedin_is_computed():
    """The invalidation check must run on every single page load (every
    page requires security.php before its own logic), before $isLoggedIn
    is derived from $_SESSION['login'] - otherwise a stale session still
    gets treated as authenticated for this entire request."""
    block = _policy_check_block()
    assert "unset($_SESSION['login'])" in block


def test_policy_check_unsets_login_on_a_fingerprint_mismatch():
    """The real condition must compare the stored fingerprint against the
    live $nax_WebProtection, not just check that *some* fingerprint
    exists - a mismatch (not just absence) must also trigger invalidation."""
    block = _policy_check_block()
    assert re.search(
        r"\$_SESSION\['policy_fingerprint'\]\s*!==\s*\$nax_WebProtection",
        block,
    ), "no comparison of the stored fingerprint against the current $nax_WebProtection was found"


def test_policy_check_also_unsets_login_when_no_fingerprint_was_ever_stamped():
    """Deliberate asymmetry from the Flask-session side: a PHP session with
    no policy_fingerprint at all (one that predates this check, or
    bypassed stamping some other way) must be treated as stale, not
    grace-passed - PHP session lifetime isn't bounded the clean way a
    signed cookie's own exp is."""
    block = _policy_check_block()
    assert re.search(
        r"!isset\(\$_SESSION\['policy_fingerprint'\]\)",
        block,
    ), "no isset() guard for a never-stamped policy_fingerprint was found"


def test_policy_check_is_guarded_by_an_existing_login_check():
    """The check must only run (and only unset login) when a session is
    actually currently marked as logged in - it must not itself be what
    establishes $_SESSION['login'] for an otherwise-unauthenticated visit."""
    block = _policy_check_block()
    assert re.search(
        r"if\s*\(\s*isset\(\$_SESSION\['login'\]\)\s*&&\s*\$_SESSION\['login'\]\s*==\s*1\s*\)",
        block,
    ), "the policy-invalidation check does not appear to be gated on an existing login=1 session"


def test_a_commented_out_mismatch_comparison_fails_the_test():
    """The exact failure mode a plain substring check has: replacing the
    real comparison with a comment must make the mismatch test fail, not
    keep passing - same discipline as the sibling fixation/logout tests
    in this file family."""
    disabled = _strip_php_comments("""
        if (isset($_SESSION['login']) && $_SESSION['login'] == 1) {
            // if (!isset($_SESSION['policy_fingerprint']) || $_SESSION['policy_fingerprint'] !== $nax_WebProtection) {
            //     unset($_SESSION['login']);
            // }
        }
    """)
    assert not re.search(r"\$_SESSION\['policy_fingerprint'\]\s*!==\s*\$nax_WebProtection", disabled)
