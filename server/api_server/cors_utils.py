"""
Shared parsing of the ``CORS_ORIGINS`` setting.

api_server_start.py's general CORS policy and mcp_endpoint.py's stricter,
never-wildcard /mcp Origin check both need the same configured list of
origins, but apply different policy on top of it (a default fallback that
includes ``"*"``, versus one that never does). This module owns only the
part that's actually shared: turning the setting's value into a list of
syntactically-valid origin strings. Each caller still owns its own default
fallback and its own stance on whether ``"*"`` is acceptable.
"""

from __future__ import annotations

from helper import get_setting_value


def parse_configured_origins() -> list[str]:
    """Return the ``CORS_ORIGINS`` setting's entries, syntactically validated only.

    Accepts either a real list (the setting's own ``array`` dataType) or a
    comma-separated string (the shape an env-var override can still arrive
    as before ``ccd()`` has had a chance to normalize it). Each entry is
    stripped of surrounding whitespace and a trailing slash; an entry is
    kept only if it's literally ``"*"`` or starts with ``http://``/``https://`` -
    anything else is silently dropped. Applies no wildcard or default-value
    policy at all - that decision belongs to each caller.
    """
    # use_cache=False: mcp_endpoint.py's own Origin check calls this on every
    # /mcp request (not just once at startup like the general CORS policy
    # does), and its docstring already claims a Settings-UI change to
    # CORS_ORIGINS takes effect live - without this, SETTINGS_SECONDARYCACHE
    # would keep serving the value from whenever this was first called.
    configured = get_setting_value("CORS_ORIGINS", use_cache=False)
    if isinstance(configured, str):
        configured = configured.split(",")
    if not isinstance(configured, list):
        configured = []

    origins = [
        str(origin).strip().rstrip("/")
        for origin in configured
        if str(origin).strip()
    ]
    return [
        origin for origin in origins
        if origin == "*" or origin.startswith("http://") or origin.startswith("https://")
    ]
