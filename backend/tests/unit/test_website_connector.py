"""Website connector acceptance tests (task 3.2, DESIGN §9.2)."""

from __future__ import annotations

import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

import pytest
from pydantic import ValidationError

from lumen.config import Settings
from lumen.connectors.base import ConnectorContext, ItemRef
from lumen.connectors.website import WebsiteConnector
from lumen.plugins.registry import load_plugins, make_connector


class LocalSite:
    def __init__(self) -> None:
        self.requests: list[str] = []
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), self._handler())
        self.base_url = f"http://127.0.0.1:{self.server.server_port}"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    def _handler(self) -> type[BaseHTTPRequestHandler]:
        site = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                site.requests.append(self.path)
                if self.path == "/robots.txt":
                    body = b"User-agent: *\nDisallow: /page-7\n"
                    content_type = "text/plain"
                elif self.path == "/sitemap.xml":
                    links = "".join(
                        f"<url><loc>{site.base_url}/page-{number}</loc></url>"
                        for number in range(1, 31)
                    )
                    body = f"<urlset>{links}</urlset>".encode()
                    content_type = "application/xml"
                elif self.path == "/":
                    body = (
                        b'<html><body><a href="/page-1">Start</a>'
                        b'<a href="mailto:info@example.com">Mail us</a>'
                        b'<a href="tel:+911234567890">Call us</a>'
                        b'<a href="javascript:void(0)">Menu</a>'
                        b'<a href="http://[broken">Broken</a></body></html>'
                    )
                    content_type = "text/html; charset=utf-8"
                elif self.path.startswith("/page-"):
                    number = self.path.removeprefix("/page-")
                    next_link = (
                        f'<a href="/page-{int(number) + 1}">Next</a>'
                        if number.isdigit() and int(number) < 30
                        else ""
                    )
                    body = (
                        "<html><head><title>Page " + number + "</title></head><body>"
                        "<nav>Navigation noise</nav><main><h1>Page "
                        + number
                        + "</h1><p>Main content "
                        + number
                        + "</p>"
                        + next_link
                        + '<a href="https://outside.example/secret">External</a>'
                        + "</main><footer>Footer noise</footer></body></html>"
                    ).encode()
                    content_type = "text/html; charset=utf-8"
                else:
                    self.send_error(404)
                    return

                self.send_response(200)
                self.send_header("Content-Type", content_type)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, format: str, *args: object) -> None:
                return

        return Handler

    def start(self) -> None:
        self.thread.start()

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)


@pytest.fixture
def local_site() -> Iterator[LocalSite]:
    site = LocalSite()
    site.start()
    try:
        yield site
    finally:
        site.close()


def connector(
    start_url: str,
    **settings: object,
) -> WebsiteConnector:
    config = {
        "start_urls": [start_url],
        "allowed_domains": [urlsplit(start_url).hostname or ""],
        "allow_private_network": True,
        **settings,
    }
    return WebsiteConnector(
        WebsiteConnector.Settings.model_validate(config),
        WebsiteConnector.Secrets(),
        ConnectorContext(settings=Settings()),
    )


async def test_crawls_sitemap_and_respects_robots_exclusion(local_site: LocalSite) -> None:
    website = connector(
        f"{local_site.base_url}/page-1",
        sitemap_url=f"{local_site.base_url}/sitemap.xml",
        max_pages=30,
    )

    refs = [item async for item in website.list_changes(None) if isinstance(item, ItemRef)]

    assert len(refs) == 29
    assert f"{local_site.base_url}/page-7" not in {ref.external_id for ref in refs}
    assert f"{local_site.base_url}/page-1" in {ref.external_id for ref in refs}
    assert "/robots.txt" in local_site.requests
    assert "/sitemap.xml" in local_site.requests
    assert not any("outside.example" in path for path in local_site.requests)

    fetched = await website.fetch(next(ref for ref in refs if ref.external_id.endswith("page-1")))
    assert fetched.title == "Page 1"
    assert fetched.mime_type == "text/html"
    assert fetched.content is not None
    html = fetched.content.decode("utf-8")
    assert "Main content 1" in html
    assert "Navigation noise" not in html
    assert "Footer noise" not in html


async def test_recursive_crawl_obeys_depth_limit(local_site: LocalSite) -> None:
    website = connector(
        f"{local_site.base_url}/page-1",
        max_depth=1,
        max_pages=30,
    )

    refs = [item async for item in website.list_changes(None) if isinstance(item, ItemRef)]

    assert [ref.external_id for ref in refs] == [
        f"{local_site.base_url}/page-1",
        f"{local_site.base_url}/page-2",
    ]


async def test_sitemap_crawl_obeys_page_limit(local_site: LocalSite) -> None:
    website = connector(
        f"{local_site.base_url}/page-1",
        sitemap_url=f"{local_site.base_url}/sitemap.xml",
        max_pages=2,
    )

    refs = [item async for item in website.list_changes(None) if isinstance(item, ItemRef)]

    assert [ref.external_id for ref in refs] == [
        f"{local_site.base_url}/page-1",
        f"{local_site.base_url}/page-2",
    ]


async def test_include_patterns_do_not_hide_links_to_matching_pages(local_site: LocalSite) -> None:
    website = connector(
        f"{local_site.base_url}/",
        max_depth=2,
        max_pages=10,
        include_patterns=["*page-1"],
    )

    refs = [item async for item in website.list_changes(None) if isinstance(item, ItemRef)]

    assert [ref.external_id for ref in refs] == [f"{local_site.base_url}/page-1"]
    assert "/" in local_site.requests
    assert "/page-1" in local_site.requests


async def test_private_site_requires_explicit_opt_in(local_site: LocalSite) -> None:
    website = WebsiteConnector(
        WebsiteConnector.Settings(
            start_urls=[f"{local_site.base_url}/page-1"],
            allowed_domains=["127.0.0.1"],
        ),
        WebsiteConnector.Secrets(),
        ConnectorContext(settings=Settings()),
    )

    result = await website.test()

    assert not result.ok
    assert "private" in result.message.lower()
    assert not local_site.requests


def test_crawl_limits_have_sane_upper_bounds(local_site: LocalSite) -> None:
    with pytest.raises(ValidationError):
        connector(f"{local_site.base_url}/page-1", max_depth=11)
    with pytest.raises(ValidationError):
        connector(f"{local_site.base_url}/page-1", max_pages=10_001)


def test_website_is_available_through_the_connector_registry(local_site: LocalSite) -> None:
    load_plugins()
    website = make_connector(
        "website",
        {
            "start_urls": [f"{local_site.base_url}/page-1"],
            "allowed_domains": ["127.0.0.1"],
            "allow_private_network": True,
        },
        {},
        ConnectorContext(settings=Settings()),
    )

    assert isinstance(website, WebsiteConnector)


# --- Website source fix (pilot change 2026-12-23) -------------------------------------


async def test_mail_phone_and_script_links_do_not_stop_the_crawl(local_site: LocalSite) -> None:
    """The original bug: one `mailto:` link failed the whole sync with "website URL must
    be a valid http or https URL"."""
    website = connector(f"{local_site.base_url}/", max_depth=1, max_pages=10)

    refs = [item async for item in website.list_changes(None) if isinstance(item, ItemRef)]

    assert [ref.external_id for ref in refs] == [
        f"{local_site.base_url}/",
        f"{local_site.base_url}/page-1",
    ]


def test_bare_start_url_becomes_https() -> None:
    settings = WebsiteConnector.Settings(start_urls=["  www.example.com  "])

    assert settings.start_urls == ["https://www.example.com/"]


@pytest.mark.parametrize("bad", ["https//www.example.com", "ftp://example.com", "https://"])
def test_invalid_start_url_is_explained_in_plain_words(bad: str) -> None:
    with pytest.raises(ValidationError) as error:
        WebsiteConnector.Settings(start_urls=[bad])

    assert "full web address" in str(error.value)


def test_empty_allowed_domains_default_to_the_start_hosts() -> None:
    settings = WebsiteConnector.Settings(
        start_urls=["https://www.example.com/about", "https://docs.example.com/"]
    )

    assert settings.allowed_domains == ["www.example.com", "docs.example.com"]


def test_allowed_domains_accept_bare_names_and_full_addresses() -> None:
    settings = WebsiteConnector.Settings(
        start_urls=["https://www.example.com/"],
        allowed_domains=["https://www.example.com/", "Example.com.", "  shop.example.com  "],
    )

    assert settings.allowed_domains == ["www.example.com", "example.com", "shop.example.com"]


def test_empty_optional_fields_mean_not_set() -> None:
    settings = WebsiteConnector.Settings(start_urls=["https://www.example.com/"], sitemap_url="")
    secrets = WebsiteConnector.Secrets.model_validate(
        {"request_header_name": "", "request_header_value": ""}
    )

    assert settings.sitemap_url is None
    assert secrets.request_header_name is None
    assert secrets.request_header_value is None


def test_bare_sitemap_url_becomes_https() -> None:
    settings = WebsiteConnector.Settings(
        start_urls=["https://www.example.com/"], sitemap_url="www.example.com/sitemap.xml"
    )

    assert settings.sitemap_url == "https://www.example.com/sitemap.xml"


def test_defaults_are_small_indexed_and_public_only() -> None:
    settings = WebsiteConnector.Settings(start_urls=["https://www.example.com/"])

    assert settings.mode == "indexed"
    assert settings.max_pages == 50
    assert settings.allow_private_network is False


async def test_live_source_never_crawls_or_stores_pages(local_site: LocalSite) -> None:
    website = connector(f"{local_site.base_url}/", mode="live")

    items = [item async for item in website.list_changes(None)]
    ids = [item async for item in website.list_all_ids()]

    assert items == [] and ids == []
    assert local_site.requests == []


async def test_live_source_test_still_checks_the_site(local_site: LocalSite) -> None:
    result = await connector(f"{local_site.base_url}/", mode="live").test()

    assert result.ok


def test_settings_errors_name_the_field_in_plain_words() -> None:
    from lumen.api.admin_sources import InvalidSettings, check_type_and_settings

    with pytest.raises(InvalidSettings) as error:
        check_type_and_settings("website", {"start_urls": ["https//bad"]}, {})

    message = str(error.value)
    assert "Start URLs" in message
    assert "full web address" in message
    assert "Value error" not in message
