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

from helper import get_setting_value_fresh, cors_origins_from_env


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
    # cors_origins_from_env() first: register_cors_origins_setting()
    # (server/initialise.py) gives the CORS_ORIGINS *environment variable*
    # outright precedence over app.conf via ccd()'s forceDefault=True, and
    # - like the separate APP_CONF_OVERRIDE mechanism - that env var is
    # never written back into app.conf, so a direct app.conf read alone
    # would silently ignore an operator's env-var allowlist in favor of
    # whatever's saved in Settings instead.
    #
    # get_setting_value_fresh(), not get_setting_value(..., use_cache=False):
    # mcp_endpoint.py's own Origin check calls this on every /mcp request (not
    # just once at startup like the general CORS policy does), and its
    # docstring already claims a Settings-UI change to CORS_ORIGINS takes
    # effect live - use_cache=False alone only bypasses SETTINGS_SECONDARYCACHE,
    # not the conf.mySettings snapshot underneath, which can lag a just-saved
    # app.conf change by minutes under load (see get_setting_value_fresh()'s
    # own docstring).
    env_origins = cors_origins_from_env()
    configured = env_origins if env_origins is not None else get_setting_value_fresh("CORS_ORIGINS")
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
