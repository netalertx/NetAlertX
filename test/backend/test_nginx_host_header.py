"""
Regression guard for the nginx Host-header forwarding this project's login
Origin check depends on.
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
def test_proxied_server_location_forwards_http_host_not_host(relative_path):
    """Every reverse-proxied /server*/ block must forward $http_host, not $host.

    nginx's $host always strips the port, while a browser's Origin header
    keeps it - api_server_start.py's login Origin check compares Origin
    against this request's own forwarded Host, so a stripped port makes
    every real login on a non-default port fail. $http_host is the raw,
    unmodified Host header the browser actually sent.
    """
    text = (REPO_ROOT / relative_path).read_text()
    assert "proxy_set_header Host $host;" not in text, (
        f"{relative_path} forwards a port-stripped Host header to the "
        "backend - use $http_host instead, or the login Origin check "
        "rejects every real request on a non-default port"
    )
    assert "proxy_set_header Host $http_host;" in text
