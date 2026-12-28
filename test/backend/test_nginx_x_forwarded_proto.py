"""
Regression guard for nginx preserving an outer reverse proxy's own
X-Forwarded-Proto, which api_server_start.py's login Origin check and
session.py's Secure cookie flag both depend on.
"""

from __future__ import annotations

from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]

NGINX_CONFIG_SOURCES = [
    "install/production-filesystem/services/config/nginx/netalertx.conf.template",
    "install/ubuntu24/netalertx.conf",
    "install/debian12/netalertx.conf",
    "install/proxmox/netalertx.conf",
]


@pytest.mark.parametrize("relative_path", NGINX_CONFIG_SOURCES)
def test_proxied_server_location_preserves_upstream_x_forwarded_proto(relative_path):
    """Every reverse-proxied /server*/ block must forward
    $proxy_x_forwarded_proto, not a bare $scheme.

    A bare $scheme is always this nginx's own view of its connection to
    its direct peer - behind the documented reverse-proxy setup
    (docs/REVERSE_PROXY.md, an external TLS-terminating proxy forwarding
    plain HTTP to this nginx), that is always "http", discarding whatever
    the real, external scheme actually was. is_secure_request()
    (server/auth/session.py) and the login Origin check
    (_request_effective_origin(), api_server_start.py) both trust this
    header from this nginx's own peer, so forwarding the wrong value makes
    the Secure cookie flag never get set, and rejects every login, on any
    TLS-terminating-reverse-proxy deployment.
    """
    text = (REPO_ROOT / relative_path).read_text()
    assert "proxy_set_header X-Forwarded-Proto $scheme;" not in text, (
        f"{relative_path} forwards its own bare $scheme as X-Forwarded-Proto - "
        "this discards an outer reverse proxy's real scheme and makes every "
        "login fail (and the session cookie never get Secure) behind a "
        "TLS-terminating reverse proxy"
    )
    assert "proxy_set_header X-Forwarded-Proto $proxy_x_forwarded_proto;" in text
    assert "map $http_x_forwarded_proto $proxy_x_forwarded_proto {" in text
