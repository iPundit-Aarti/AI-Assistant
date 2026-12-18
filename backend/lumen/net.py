"""Private-address blocking shared by everything that calls a URL an admin typed in (DESIGN
§19.1 "Server-side request forgery"): the website and other connectors (tasks 3.1, 3.2)
and HTTP tools (task 8.3).

A URL must use http or https, name a host and carry no credentials. Its host must resolve
only to global addresses, unless the admin allowed private networks for that source or
tool. Known gap (PROGRESS, task 11.2): the name is resolved once for the check and again
for the request (DNS rebinding).
"""

from __future__ import annotations

import asyncio
import ipaddress
import socket
from urllib.parse import urlsplit


class BlockedAddress(ValueError):
    """The URL is invalid, or targets a private, loopback, link-local or otherwise
    non-global address."""


async def check_public_url(url: str, *, allow_private_network: bool = False) -> None:
    """Raise `BlockedAddress` unless the URL may be called (see the module docstring)."""
    try:
        parsed = urlsplit(url)
        hostname = parsed.hostname
        port = parsed.port
    except ValueError:
        raise BlockedAddress("URL is invalid") from None
    if parsed.scheme.lower() not in {"http", "https"} or not hostname:
        raise BlockedAddress("URL must use http or https and include a hostname")
    if parsed.username is not None or parsed.password is not None:
        raise BlockedAddress("URLs with embedded credentials are not allowed")
    if allow_private_network:
        return

    try:
        addresses = [ipaddress.ip_address(hostname)]
    except ValueError:
        try:
            results = await asyncio.to_thread(
                socket.getaddrinfo, hostname, port, type=socket.SOCK_STREAM
            )
            addresses = [ipaddress.ip_address(result[4][0]) for result in results]
        except (OSError, ValueError, IndexError):
            raise BlockedAddress("URL hostname could not be safely resolved") from None

    if not addresses or any(not address.is_global for address in addresses):
        raise BlockedAddress(
            "private, loopback, link-local, and non-global network targets are blocked; "
            "enable allow_private_network only for a trusted intranet"
        )
