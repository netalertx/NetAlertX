"""
Regression guard against install/production-filesystem/tmp/nginx/active-config/
netalertx.conf drifting away from the real template it's a pre-rendered
fallback copy of.

start-nginx.sh renders the real template (netalertx.conf.template) via
envsubst on every normal startup, overwriting this seed file - it is only
ever actually served if that envsubst call fails. Because it's committed to
the repo and never regenerated as part of any build step, every security
fix made to the real template (the is_trusted/sec_legacy Origin gate, the
X-Forwarded-Proto map, the whole /server/ proxy block, etc.) silently never
reaches this fallback copy unless someone remembers to redo this by hand.
This test makes that drift a CI failure instead of a silent gap: the
fallback-of-last-resort stays fails-safe (missing /server/ means newui's API
calls 404, not an auth bypass) but was found to be badly stale when this
test was first written.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
TEMPLATE_PATH = REPO_ROOT / "install/production-filesystem/services/config/nginx/netalertx.conf.template"
SEED_PATH = REPO_ROOT / "install/production-filesystem/tmp/nginx/active-config/netalertx.conf"

# The same default values docker-compose.yml and start-nginx.sh themselves
# fall back to when nothing overrides them - a default/vanilla install, not
# an arbitrary choice.
_DEFAULT_ENV = {
    "LISTEN_ADDR": "0.0.0.0",
    "PORT": "20211",
    "BACKEND_PORT": "20212",
    "NGINX_USER_DIRECTIVE": "",
}


def _render_template_with_defaults() -> str:
    """Render netalertx.conf.template via the real envsubst binary, with the
    same default values a vanilla install would use - exactly what
    start-nginx.sh's own envsubst call would have produced, so this is a
    direct comparison against the real mechanism, not a re-implementation
    of it."""
    result = subprocess.run(
        ["envsubst", "${LISTEN_ADDR} ${PORT} ${NGINX_USER_DIRECTIVE} ${BACKEND_PORT}"],
        input=TEMPLATE_PATH.read_text(),
        capture_output=True,
        text=True,
        env={**os.environ, **_DEFAULT_ENV},
        timeout=10,
    )
    assert result.returncode == 0, f"envsubst failed: {result.stderr}"
    return result.stdout


def test_active_config_seed_matches_a_fresh_render_of_the_real_template():
    """The committed fallback-of-last-resort seed must be byte-identical to
    a fresh envsubst render of the current template - if it isn't, every
    nginx-level fix made to the template since this file was last
    regenerated (an Origin check, a proxy header, a whole location block)
    is silently absent from the one path this file is ever actually
    served on. Regenerate it (the same envsubst invocation this test uses)
    rather than loosening this assertion."""
    rendered = _render_template_with_defaults()
    seed = SEED_PATH.read_text()
    assert rendered == seed, (
        "install/production-filesystem/tmp/nginx/active-config/netalertx.conf "
        "has drifted from netalertx.conf.template - regenerate it with:\n"
        "  envsubst '${LISTEN_ADDR} ${PORT} ${NGINX_USER_DIRECTIVE} ${BACKEND_PORT}' "
        "< install/production-filesystem/services/config/nginx/netalertx.conf.template "
        "> install/production-filesystem/tmp/nginx/active-config/netalertx.conf\n"
        "(with LISTEN_ADDR=0.0.0.0 PORT=20211 BACKEND_PORT=20212 NGINX_USER_DIRECTIVE='' in the environment)"
    )
