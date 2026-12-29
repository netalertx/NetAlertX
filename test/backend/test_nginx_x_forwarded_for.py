"""
Regression guard for the nginx X-Forwarded-For forwarding the login rate
limiter depends on.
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
def test_proxied_server_location_forwards_remote_addr_not_proxy_add(relative_path):
    """Every reverse-proxied /server*/ block must forward $remote_addr, not
    $proxy_add_x_forwarded_for, as X-Forwarded-For.

    $proxy_add_x_forwarded_for appends to whatever X-Forwarded-For the client
    already sent, so a caller can prepend its own fake entry. The login
    rate limiter (_get_login_client_ip(), api_server_start.py) trusts the
    first X-Forwarded-For entry whenever its direct peer is loopback - with
    $proxy_add_x_forwarded_for, that first entry is attacker-controlled,
    letting a caller pick a fresh rate-limit bucket on every login attempt.
    $remote_addr is nginx's own view of the direct connecting peer, which a
    client cannot forge.
    """
    text = (REPO_ROOT / relative_path).read_text()
    assert "proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;" not in text, (
        f"{relative_path} forwards a client-spoofable X-Forwarded-For header "
        "to the backend - use $remote_addr instead, or the login rate "
        "limiter can be bypassed by sending a fake leading entry"
    )
    assert "proxy_set_header X-Forwarded-For $remote_addr;" in text
