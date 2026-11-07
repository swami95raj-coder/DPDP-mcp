"""Small network helpers shared by the crawler, the server and the source checkers."""
from __future__ import annotations

import ipaddress
import os
import socket
import ssl


def ssl_context() -> ssl.SSLContext:
    """Verified TLS using certifi's CA bundle (some Python installs ship without system CAs)."""
    try:
        import certifi
        return ssl.create_default_context(cafile=certifi.where())
    except ImportError:
        return ssl.create_default_context()


def non_public_address(host: str) -> str | None:
    """The first private/loopback/link-local/reserved address `host` resolves to, or None if all are public.

    Raises OSError if the host can't be resolved. DPDP_ALLOW_PRIVATE=1 turns the check off for local testing.
    """
    if os.environ.get("DPDP_ALLOW_PRIVATE") == "1":
        return None
    for info in socket.getaddrinfo(host, None):
        ip = ipaddress.ip_address(info[4][0])
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast:
            return str(ip)
    return None


def host_is_public(host: str) -> bool:
    """False for hosts that are unresolvable or resolve to internal addresses. Links and redirects are chosen by the
    scanned site, so they must not be able to point the scanner at an internal network."""
    try:
        return non_public_address(host) is None
    except OSError:
        return False
