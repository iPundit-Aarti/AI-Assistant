"""Task 11.2 Check, DESIGN §19.1 "Server-side request forgery": the website connector
blocks private addresses unless an admin allows them for the source. HTTP tools get the
same check when they arrive (phase 8).

The check (`validate_public_url`) comes from tasks 3.1 and 3.2; their tests are run here
too. Every redirect is checked again, because the connector follows redirects itself.

Known gap, written down in PROGRESS: a name is resolved once for the check and again for
the request (DNS rebinding). Only admins can add website sources."""

# The imported tests run here as well.
# ruff: noqa: F401

from __future__ import annotations

import httpx
import pytest
import respx

from lumen.config import Settings
from lumen.connectors.base import ConnectorContext, ConnectorError
from lumen.connectors.common import PrivateNetworkError, validate_public_url
from lumen.connectors.website import WebsiteConnector

from ..unit.test_connector_http import (
    test_hostnames_resolving_to_private_ips_are_refused,
    test_private_ip_urls_are_refused_unless_explicitly_allowed,
)
from ..unit.test_website_connector import local_site, test_private_site_requires_explicit_opt_in

PUBLIC = "93.184.216.34"  # a public address; no test sends anything to it


@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.1:5432/",  # this machine
        "http://0.0.0.0/",
        "http://10.0.0.5/",  # private networks
        "http://172.16.0.1/",
        "http://192.168.1.1/",
        "http://100.100.100.100/",  # shared address space (Tailscale uses it)
        "http://169.254.169.254/latest/meta-data/",  # cloud metadata
        "http://[::1]/",  # IPv6 loopback
        "http://[fd00::1]/",  # IPv6 private
        "http://[fe80::1]/",  # IPv6 link-local
        "http://[::ffff:127.0.0.1]/",  # IPv4 loopback written as IPv6
    ],
)
async def test_private_and_local_addresses_are_refused(url: str) -> None:
    with pytest.raises(PrivateNetworkError):
        await validate_public_url(url)


@pytest.mark.parametrize(
    "url",
    [
        "file:///etc/passwd",
        "ftp://example.com/",
        "gopher://example.com/",
        "http:///no-host",
        f"http://user:secret@{PUBLIC}/",  # credentials in the URL
        "http://[not-an-address/",
    ],
)
async def test_other_schemes_credentials_and_bad_urls_are_refused_even_when_allowed(
    url: str,
) -> None:
    for allow in (False, True):
        with pytest.raises(PrivateNetworkError):
            await validate_public_url(url, allow_private_network=allow)


async def test_a_public_address_is_allowed() -> None:
    await validate_public_url(f"https://{PUBLIC}/page")


async def test_one_private_address_among_public_ones_is_enough_to_refuse(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def addresses(*args: object, **kwargs: object) -> list[tuple[object, ...]]:
        return [(2, 1, 6, "", (PUBLIC, 443)), (2, 1, 6, "", ("10.0.0.5", 443))]

    monkeypatch.setattr("lumen.connectors.common.socket.getaddrinfo", addresses)
    with pytest.raises(PrivateNetworkError):
        await validate_public_url("https://mixed.example/")


async def test_a_name_that_cannot_be_resolved_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    def fails(*args: object, **kwargs: object) -> list[tuple[object, ...]]:
        raise OSError("no such name")

    monkeypatch.setattr("lumen.connectors.common.socket.getaddrinfo", fails)
    with pytest.raises(PrivateNetworkError):
        await validate_public_url("https://nowhere.example/")


# --- Redirects --------------------------------------------------------------------------------


def website(*domains: str, allow_private_network: bool = False) -> WebsiteConnector:
    return WebsiteConnector(
        WebsiteConnector.Settings(
            start_urls=[f"http://{domains[0]}/"],
            allowed_domains=list(domains),
            allow_private_network=allow_private_network,
        ),
        WebsiteConnector.Secrets(),
        ConnectorContext(settings=Settings()),
    )


@respx.mock(assert_all_called=False)  # the inside route must never be called
async def test_a_public_page_cannot_redirect_to_a_private_address(
    respx_mock: respx.MockRouter,
) -> None:
    """Even with the private address in allowed_domains, the redirect target is checked."""
    metadata = "169.254.169.254"
    respx_mock.get(f"http://{PUBLIC}/").mock(
        return_value=httpx.Response(302, headers={"Location": f"http://{metadata}/latest/"})
    )
    inside = respx_mock.get(f"http://{metadata}/latest/").mock(return_value=httpx.Response(200))

    connector = website(PUBLIC, metadata)
    async with connector._http() as http:
        with pytest.raises(PrivateNetworkError):
            await connector._request(http, f"http://{PUBLIC}/")
    assert not inside.called


@respx.mock(assert_all_called=False)  # nor the outside one
async def test_a_redirect_outside_the_allowed_domains_is_refused(
    respx_mock: respx.MockRouter,
) -> None:
    respx_mock.get(f"http://{PUBLIC}/").mock(
        return_value=httpx.Response(302, headers={"Location": "http://elsewhere.example/"})
    )
    elsewhere = respx_mock.get("http://elsewhere.example/").mock(return_value=httpx.Response(200))

    connector = website(PUBLIC)
    async with connector._http() as http:
        with pytest.raises(ConnectorError, match="allowed_domains"):
            await connector._request(http, f"http://{PUBLIC}/")
    assert not elsewhere.called


@respx.mock
async def test_endless_redirects_stop() -> None:
    respx.get(f"http://{PUBLIC}/").mock(
        return_value=httpx.Response(302, headers={"Location": f"http://{PUBLIC}/"})
    )
    connector = website(PUBLIC)
    async with connector._http() as http:
        with pytest.raises(ConnectorError, match="redirect limit"):
            await connector._request(http, f"http://{PUBLIC}/")
