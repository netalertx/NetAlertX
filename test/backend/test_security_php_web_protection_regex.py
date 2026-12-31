"""
Regression guard for getConfigLine() lookup patterns in security.php/index.php
that read a setting's value from app.conf.

This simulates PHP's own preg_grep()/explode() semantics in Python against
realistic app.conf content rather than executing the real PHP - a static
simulation, not because no PHP binary is available (php83 is, confirmed
live elsewhere in test/backend/, e.g. test_app_conf_string_escaping.py),
but because this test is specifically about the *pattern's* matching
behavior in isolation, not a full security.php/index.php request.

The bug class: an unanchored '.*=' pattern (instead of the narrower '\\s*=')
also matches that same setting's own '<KEY>__metadata={' line, which always
precedes the real value line in a real, fully-initialized app.conf.
preg_grep() returns the first match in file order, so the metadata line's
'{' is read as the setting's value instead of the real one. First found for
SETPWD_enable_password (web password protection silently never activating);
the identical pattern also existed for GRAPHQL_PORT in both files (the
wrong port silently breaking the local-password login relay whenever
app.conf's GRAPHQL_PORT__metadata line happens to precede its value line).
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
SECURITY_PHP = REPO_ROOT / "front/php/templates/security.php"
INDEX_PHP = REPO_ROOT / "front/index.php"

# A realistic slice of app.conf for each setting: the metadata block (always
# written) genuinely precedes the real value line, matching this project's
# actual file layout.
_REALISTIC_CONFIG_LINES = {
    "SETPWD_enable_password": [
        "SETPWD_enable_password__metadata={\n",
        '  "function": "enable_password",\n',
        '  "type": {\n',
        '    "dataType": "boolean",\n',
        "  }\n",
        "}\n",
        "SETPWD_enable_password=True\n",
    ],
    "GRAPHQL_PORT": [
        "GRAPHQL_PORT__metadata={}\n",
        "GRAPHQL_PORT=20212\n",
    ],
}

_EXPECTED_VALUE = {
    "SETPWD_enable_password": "True",
    "GRAPHQL_PORT": "20212",
}

# (setting key, file, whether this exact combination is actually looked up there)
_LOOKUP_SITES = [
    ("SETPWD_enable_password", SECURITY_PHP),
    ("GRAPHQL_PORT", SECURITY_PHP),
    ("GRAPHQL_PORT", INDEX_PHP),
]


def _get_config_line_value(pattern: str, config_lines: list[str]) -> str | None:
    """Python re-implementation of security.php's/index.php's getConfigLine(), index [1]."""
    for line in config_lines:
        if re.match(pattern, line):
            parts = line.split("=")
            return parts[1] if len(parts) > 1 else None
    return None


def _config_line_pattern(key: str, source: Path) -> str:
    """Extract the regex literal *source* passes to getConfigLine() for
    *key*, converting PHP's '/pattern/' delimiters to a plain
    Python-usable pattern string."""
    text = source.read_text()
    match = re.search(rf"getConfigLine\('/(\^{re.escape(key)}[^']*)/'", text)
    assert match, f"could not find the {key} getConfigLine() call in {source}"
    return match.group(1)


@pytest.mark.parametrize("key,source", _LOOKUP_SITES, ids=[f"{k}@{s.name}" for k, s in _LOOKUP_SITES])
def test_config_line_pattern_reads_the_real_value_not_the_metadata_line(key, source):
    """Every getConfigLine() pattern for a setting that also has a
    '<KEY>__metadata=' sibling line must resolve to the real value, not the
    metadata line that precedes it in a real app.conf."""
    pattern = _config_line_pattern(key, source)
    value = _get_config_line_value(pattern, _REALISTIC_CONFIG_LINES[key])
    assert value is not None and value.strip() == _EXPECTED_VALUE[key], (
        f"{source.name}'s getConfigLine() pattern for {key} ({pattern!r}) "
        f"matched the metadata line instead of the real value line, "
        f"resolving to {value!r} instead of {_EXPECTED_VALUE[key]!r}"
    )


@pytest.mark.parametrize("key,source", _LOOKUP_SITES, ids=[f"{k}@{s.name}" for k, s in _LOOKUP_SITES])
def test_config_line_pattern_uses_the_safe_whitespace_only_anchor(key, source):
    """Every getConfigLine() pattern for one of these settings must use the
    narrow '\\s*=' anchor (the convention LDAP_enabled's own lookup already
    uses), not a looser, separately-invented one that happens to collide
    with that same setting's own metadata line."""
    pattern = _config_line_pattern(key, source)
    assert pattern == rf"^{key}\s*=", (
        f"{source.name}'s {key} lookup should use the '\\s*=' convention, got {pattern!r}"
    )
