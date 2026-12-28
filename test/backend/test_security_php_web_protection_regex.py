"""
Regression guard for security.php's SETPWD_enable_password lookup regex.

No PHP binary exists in this devcontainer image (confirmed, same constraint
as test_security_php_logout.py/test_security_php_session_fixation.py), so
this simulates PHP's own preg_grep()/explode() semantics in Python against
realistic app.conf content rather than executing the real PHP.

The bug: getConfigLine() is called with '/^SETPWD_enable_password.*=/' - the
permissive '.*=' (not '\\s*=', the pattern LDAP_enabled's own lookup right
next to it correctly uses) also matches the
'SETPWD_enable_password__metadata={' line that always precedes the real
value line in a real, fully-initialized app.conf. preg_grep() returns the
first match in file order, so the metadata line's '{' is read as the
setting's value instead of the real 'True'/'False' - web password
protection can silently never activate, regardless of the real setting.
"""

from __future__ import annotations

import re
from pathlib import Path

SECURITY_PHP = Path(__file__).resolve().parents[2] / "front/php/templates/security.php"

# A realistic slice of app.conf: the metadata block (always written) genuinely
# precedes the real value line, matching this project's actual file layout.
_REALISTIC_CONFIG_LINES = [
    "SETPWD_enable_password__metadata={\n",
    '  "function": "enable_password",\n',
    '  "type": {\n',
    '    "dataType": "boolean",\n',
    "  }\n",
    "}\n",
    "SETPWD_enable_password=True\n",
]


def _get_config_line_value(pattern: str, config_lines: list[str]) -> str | None:
    """Python re-implementation of security.php's getConfigLine(), index [1]."""
    for line in config_lines:
        if re.match(pattern, line):
            parts = line.split("=")
            return parts[1] if len(parts) > 1 else None
    return None


def _web_protection_pattern() -> str:
    """Extract the regex literal security.php passes to getConfigLine() for
    SETPWD_enable_password, converting PHP's '/pattern/' delimiters to a
    plain Python-usable pattern string."""
    text = SECURITY_PHP.read_text()
    match = re.search(r"getConfigLine\('/(\^SETPWD_enable_password[^']*)/'", text)
    assert match, "could not find the SETPWD_enable_password getConfigLine() call in security.php"
    return match.group(1)


def test_web_protection_regex_reads_the_real_value_not_the_metadata_line():
    """The regex security.php uses for SETPWD_enable_password must resolve
    to the real 'True'/'False' value line, not the __metadata line that
    precedes it in a real app.conf - otherwise web password protection can
    silently never activate."""
    pattern = _web_protection_pattern()
    value = _get_config_line_value(pattern, _REALISTIC_CONFIG_LINES)
    assert value is not None and value.strip().lower() == "true", (
        f"SETPWD_enable_password's getConfigLine() pattern ({pattern!r}) "
        f"matched the metadata line instead of the real value line, "
        f"resolving to {value!r} instead of 'True'"
    )


def test_web_protection_regex_matches_ldap_enabled_s_own_safe_pattern():
    """LDAP_enabled's own lookup (same file, 3 lines below) already uses the
    correct, narrower '\\s*=' anchor - SETPWD_enable_password's pattern
    should use the identical convention, not a separately-invented, looser
    one that happens to collide with the metadata line's own '=' character."""
    pattern = _web_protection_pattern()
    assert pattern == r"^SETPWD_enable_password\s*=", (
        f"expected the same '\\s*=' convention LDAP_enabled's own lookup uses, got {pattern!r}"
    )
