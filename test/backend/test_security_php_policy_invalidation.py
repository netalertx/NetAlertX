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

This checks the static source for the fix's actual shape rather than
executing it - not because no PHP binary is available (php83 is,
confirmed live elsewhere in test/backend/, e.g.
test_app_conf_string_escaping.py), but because security.php/index.php
require a full request context (session, DB, their own auth checks)
that's heavier to stand up than this policy-invalidation-specific
control-flow check needs.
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


def _fingerprint_and_check_block() -> str:
    """Text from the policy fingerprint's own computation through (not
    including) $nax_Password - where both the fingerprint and the
    invalidation check must live, unconditionally, before the
    protection-required branch (`if ($nax_WebProtection == 'true')`)
    starts further down."""
    text = _security_php_text()
    start = text.index("$nax_PolicyFingerprint =")
    end = text.index("$nax_Password = getConfigValue(")
    assert start < end
    return _strip_php_comments(text[start:end])


def _index_php_login_user_block() -> str:
    text = INDEX_PHP.read_text()
    match = re.search(r"function login_user\(\): void \{(.*?)\n\}", text, re.DOTALL)
    assert match is not None, "front/index.php's login_user() was not found - has it moved or been renamed?"
    return _strip_php_comments(match.group(1))


def test_fingerprint_is_built_from_both_settings_separately():
    """The fingerprint must not just reuse $nax_WebProtection (the
    collapsed SETPWD_enable_password OR LDAP_enabled value) - two
    configurations that both evaluate to "protection required" (e.g.
    password-only, then password+LDAP) are still different policies, and
    collapsing them into one shared value would let a session survive an
    LDAP toggle that doesn't happen to change $nax_WebProtection itself."""
    text = _security_php_text()
    definition_match = re.search(r"\$nax_PolicyFingerprint\s*=\s*([^;]+);", text)
    assert definition_match is not None, "$nax_PolicyFingerprint's own definition was not found"
    definition = definition_match.group(1)
    assert "$nax_WebProtection" not in definition, "the fingerprint must not be defined in terms of the collapsed $nax_WebProtection value"
    assert "$nax_SetpwdEnabled" in definition and "$nax_LdapEnabled" in definition, (
        "the fingerprint must be built from both raw settings separately"
    )


def test_bearer_branch_stamps_the_policy_fingerprint():
    """The Bearer-token branch must record the policy in effect at the
    moment it authenticates, not just set login=1 with nothing to compare
    against later."""
    block = _bearer_branch_block()
    assert "$_SESSION['login'] = 1" in block
    assert "$_SESSION['policy_fingerprint'] = $nax_PolicyFingerprint" in block


def test_bridge_branch_stamps_the_policy_fingerprint():
    """Same requirement for the Flask-session-bridge branch."""
    block = _bridge_success_block()
    assert "$_SESSION['login'] = 1" in block
    assert "$_SESSION['policy_fingerprint'] = $nax_PolicyFingerprint" in block


def test_login_user_stamps_the_policy_fingerprint():
    """Same requirement for a direct password/LDAP login through index.php."""
    block = _index_php_login_user_block()
    assert "$_SESSION['login'] = 1" in block
    assert "$_SESSION['policy_fingerprint'] = $nax_PolicyFingerprint" in block


def test_login_user_declares_nax_policyfingerprint_as_global():
    """login_user() reads $nax_PolicyFingerprint (set at file scope in
    security.php, required before index.php's own logic runs) - without
    declaring it `global`, PHP would see an undefined local variable
    instead, stamping an empty/null fingerprint that could never
    legitimately match anything later."""
    text = INDEX_PHP.read_text()
    match = re.search(r"function login_user\(\): void \{\s*global ([^;]+);", text)
    assert match is not None, "login_user()'s global declaration was not found"
    assert "$nax_PolicyFingerprint" in match.group(1)


def test_policy_check_runs_before_the_protection_required_branch():
    """The invalidation check must run on every single page load,
    unconditionally - not just while protection currently happens to be
    enabled. Nesting it inside `if ($nax_WebProtection == 'true')` would
    freeze a stale login in place the moment protection is disabled
    (since that whole branch, including the check, would then be
    skipped), letting it silently reappear valid again if protection is
    later re-enabled to a policy whose fingerprint happens to match what
    was stamped before."""
    text = _strip_php_comments(_security_php_text())
    check_pos = text.index("unset($_SESSION['login'])")
    branch_pos = text.index("if ($nax_WebProtection == 'true')")
    assert check_pos < branch_pos, "the invalidation check must run before (outside) the protection-required branch, not inside it"


def test_a_commented_out_unset_fails_the_ordering_test():
    """The exact failure mode an unstripped substring/position check has:
    commenting out the real unset() call must make the ordering assertion
    fail (or error, since the text to find is gone entirely), not keep
    passing just because the dead text still sits before the branch
    position-wise - same discipline as the sibling mismatch-comparison
    negative control in this file."""
    disabled = _strip_php_comments("""
        if (isset($_SESSION['login']) && $_SESSION['login'] == 1) {
            // unset($_SESSION['login']);
        }
        if ($nax_WebProtection == 'true') {
    """)
    assert "unset($_SESSION['login'])" not in disabled


def test_policy_check_unsets_login_on_a_fingerprint_mismatch():
    """The real condition must compare the stored fingerprint against the
    live $nax_PolicyFingerprint, not just check that *some* fingerprint
    exists - a mismatch (not just absence) must also trigger invalidation."""
    block = _fingerprint_and_check_block()
    assert re.search(
        r"\$_SESSION\['policy_fingerprint'\]\s*!==\s*\$nax_PolicyFingerprint",
        block,
    ), "no comparison of the stored fingerprint against the current $nax_PolicyFingerprint was found"


def test_policy_check_also_unsets_login_when_no_fingerprint_was_ever_stamped():
    """Deliberate asymmetry from the Flask-session side: a PHP session with
    no policy_fingerprint at all (one that predates this check, or
    bypassed stamping some other way) must be treated as stale, not
    grace-passed - PHP session lifetime isn't bounded the clean way a
    signed cookie's own exp is."""
    block = _fingerprint_and_check_block()
    assert re.search(
        r"!isset\(\$_SESSION\['policy_fingerprint'\]\)",
        block,
    ), "no isset() guard for a never-stamped policy_fingerprint was found"


def test_policy_check_is_guarded_by_an_existing_login_check():
    """The check must only run (and only unset login) when a session is
    actually currently marked as logged in - it must not itself be what
    establishes $_SESSION['login'] for an otherwise-unauthenticated visit."""
    block = _fingerprint_and_check_block()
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
            // if (!isset($_SESSION['policy_fingerprint']) || $_SESSION['policy_fingerprint'] !== $nax_PolicyFingerprint) {
            //     unset($_SESSION['login']);
            // }
        }
    """)
    assert not re.search(r"\$_SESSION\['policy_fingerprint'\]\s*!==\s*\$nax_PolicyFingerprint", disabled)
