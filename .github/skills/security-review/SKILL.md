---
name: netalertx-security-review
description: Adversarial security review of NetAlertX's authentication, session, CORS, and settings-gating mechanisms. Use before merging any change that touches auth, sessions, CORS, rate limiting, or a setting that gates access.
---

# Security Review

## When to use

Before merging (or as an independent-review brief for) any change touching: `server/auth/`, `server/api_server/api_server_start.py`'s auth-adjacent routes, `server/api_server/cors_utils.py`, `front/php/templates/security.php`/`front/index.php`'s login/session logic, or any setting that gates who can access the app (`SETPWD_*`, `LDAP_*`, `CORS_ORIGINS`, `API_TOKEN`).

## Standing discipline

- Read the actual current code at the cited location before accepting or rejecting a claim - never reason from a comment, docstring, or an earlier review's own quoted snippet alone.
- Live-verify where practical: restart the backend to pick up a code change (a running process never does this on its own), flip the real setting via `app.conf`, and confirm the behavior with a real `curl`/cookie-jar request rather than trusting a unit-mocked assertion alone - several real, exploitable gaps in this codebase were only ever caught by actually exercising the live path, not by reading the code or the tests.
- For a finding that claims a test is too weak to catch a bug, prove it: make the described-as-undetectable change for real, rerun, confirm the test actually goes red, then revert. Don't accept or reject the claim on reasoning alone.
- Report CONFIRMED (verified against current code, ideally live) separately from SUSPECTED (plausible, not yet verified) - don't blur the two.

## Bug classes to check for specifically

Each one below is a real gap found and fixed in this codebase, not a hypothetical - check the current diff/code against each one explicitly, don't just scan for whether the code "looks secure."

1. **Independent reads of related settings (TOCTOU).** If one decision depends on more than one setting (e.g. "is credential-checking required" = `SETPWD_enable_password` OR `LDAP_enabled`), check whether they're read from a single snapshot or via separate calls. Two independent reads straddling a settings save can combine an old value for one with a new value for the other, producing an answer neither the pre- nor post-save configuration would give. Fix pattern in this codebase: `get_setting_values_fresh()` (`server/helper.py`), one `app.conf` read for the whole batch.

2. **`use_cache=False` is not "fresh."** `get_setting_value(key, use_cache=False)` only skips `SETTINGS_SECONDARYCACHE` - it does not bypass `conf.mySettings`, a process-wide snapshot refreshed only by the main loop's own periodic `importConfigs()` cycle, confirmed to lag a just-saved change by minutes under load. Any security-gating setting read this way is reading a stale value for as long as that cycle takes to turn over. Fix pattern: `get_setting_value_fresh()`/`get_setting_values_fresh()`.

3. **Override/env-var precedence silently dropped by a "direct read" fix.** `APP_CONF_OVERRIDE`/`app_conf_override.json` and the dedicated `CORS_ORIGINS` environment variable are both applied in memory by `importConfigs()`'s `ccd()` calls and always win over `app.conf` - but neither is ever written back into the file. A naive "read `app.conf` directly for freshness" fix (the obvious fix for bug class 2) silently un-fixes a deployment that set the setting only via one of these mechanisms. Check: does the fresh-read path check the override layer(s) first?

4. **Raw override values used without type conversion.** A JSON string `"false"` read from an override file and handed to `bool()` directly evaluates to `True` in Python - silently inverting an operator's own explicit override. Check that any value pulled from outside the normal settings pipeline goes through the same type-coercion the pipeline would have applied (`setting_value_to_python_type()`), not a raw `bool()`/`int()` cast.

5. **A credential/session that doesn't bind to the authorization state it was issued under.** If a session/token is issued while some gate is open (e.g. password protection disabled), check whether it remains valid after that gate closes. A session should fail (quietly, as a routine re-auth, not a tampering alert) once the policy it was issued under no longer holds - not just once its own expiry passes. Check every place a session gets *adopted* into a second, independent credential (e.g. a legacy-session bridge) for the same binding - adoption without re-verification on every subsequent request reopens the gap even if the primary credential already has it closed.

6. **Asymmetric checks between sibling endpoints.** If two endpoints share a threat model (e.g. every cookie-authenticated route needs the same Origin check + CSRF header), grep for every call site of the shared check function and confirm each sibling endpoint actually calls it - a newer endpoint (logout, session-status) is the most likely to have been added without the same guard the original got.

7. **One weaker credential reachable through a stronger one's trusted surface.** If two independent authority models coexist (e.g. a short-lived browser session alongside a long-lived machine Bearer token), check whether an area gated by the stronger credential (an existing page that already hands the Bearer token to any authenticated session) is reachable via the weaker one. This doesn't have to be newly introduced by the change under review to be worth flagging - note explicitly whether the exposure is new or pre-existing and merely newly reachable; don't let "it already existed" become a reason to skip flagging it.

8. **Shared-bucket rate limiting.** A per-IP limiter shared across multiple legitimate users (NAT, a corporate proxy) or across multiple login paths (a legacy relay sharing the same bucket as a newer endpoint) can let one attacker lock out everyone behind the same address. Splitting buckets per-path doesn't fix the NAT-sharing problem by itself - note that distinction rather than treating a bucket split as a complete fix.

9. **A test that a comment can satisfy.** A substring/presence check (`"session_regenerate_id(" in block`) can pass against a commented-out call. Check that security-critical tests strip comments or isolate the real condition expression, not just search for the function name appearing anywhere in the block.

## Applying this as a review brief

When handing this skill to a fresh reviewer: name the files in scope, point them at the bug-class checklist above, and ask them to check each class against the actual diff/current code. Expect a file/line citation for every claim, and a CONFIRMED/SUSPECTED label on each finding per the Standing Discipline above.
