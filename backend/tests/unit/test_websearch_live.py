"""Live web answers and multi-URL research (pilot parts C2 and C3): safe queries, direct
page fetches with redirect, private-address and robots checks, in-memory caches, ranking,
and the web sources given to the model. Recorded responses only (respx)."""

from __future__ import annotations

import uuid

import httpx
import pytest
import respx

from lumen.plugins.types import Finding, Findings
from lumen.websearch import live, pages, research
from lumen.websearch.types import SearchResult

SITE = "http://docs.example.test"


class FakeScreener:
    """Finds the word 'Alice' as a PERSON."""

    def screen(self, text: str) -> Findings:
        start = text.find("Alice")
        if start < 0:
            return Findings()
        return Findings(items=(Finding("PERSON", start, start + 5, 0.9),))

    def redact(self, text: str, findings: Findings) -> str:
        for item in sorted(findings.items, key=lambda f: f.start, reverse=True):
            text = text[: item.start] + f"[{item.entity_type}]" + text[item.end :]
        return text


@pytest.fixture(autouse=True)
def _clear() -> None:
    pages.PAGE_CACHE.clear()
    pages._ROBOTS.clear()
    live.ANSWER_CACHE.clear()


# --- Safe query ------------------------------------------------------------------------------


def test_safe_query_removes_personal_data() -> None:
    assert live.safe_query("leave policy for Alice", FakeScreener()) == "leave policy for"


def test_safe_query_with_nothing_left_is_none() -> None:
    assert live.safe_query("Alice", FakeScreener()) is None
    assert live.safe_query("  \n ", FakeScreener()) is None


def test_safe_query_is_short_and_one_line() -> None:
    query = live.safe_query("a\nb " + "x" * 500, FakeScreener())
    assert query is not None
    assert "\n" not in query
    assert len(query) <= live.MAX_QUERY_CHARS


def test_site_query_limits_to_the_domains() -> None:
    assert live.site_query("leave", ["a.test"]) == "leave site:a.test"
    assert live.site_query("leave", ["a.test", "b.test"]) == "leave (site:a.test OR site:b.test)"


def test_in_domains_accepts_subdomains_only_of_allowed_hosts() -> None:
    assert live.in_domains("https://docs.a.test/x", ["a.test"])
    assert live.in_domains("https://a.test/", ["a.test"])
    assert not live.in_domains("https://evil-a.test/", ["a.test"])
    assert not live.in_domains("mailto:x@a.test", ["a.test"])


def test_site_domains_default_to_the_start_hosts() -> None:
    site = live.site_from_config(uuid.uuid4(), "Docs", {"start_urls": ["https://Docs.A.test/x"]})
    assert site.domains == ["docs.a.test"]


# --- Ranking ---------------------------------------------------------------------------------


def test_best_passage_has_the_most_query_words() -> None:
    text = "Intro about the company.\n\n" + "filler " * 300 + "\n\nAnnual leave is 20 days."
    best = pages.best_passage(text, "annual leave days")
    assert "Annual leave is 20 days." in best


def test_score_counts_query_words() -> None:
    assert pages.score("annual leave", "Annual leave is 20 days") > pages.score(
        "annual leave", "Parking rules"
    )


# --- Direct fetch ----------------------------------------------------------------------------


def _robots(allow: bool = True) -> None:
    rules = "User-agent: *\nAllow: /\n" if allow else "User-agent: *\nDisallow: /\n"
    respx.get(f"{SITE}/robots.txt").respond(text=rules)


@respx.mock
async def test_fetch_page_reads_visible_text() -> None:
    _robots()
    respx.get(f"{SITE}/leave").respond(
        html="<html><head><title>Leave</title><script>x()</script></head>"
        "<body><h1>Leave</h1><p>20 days a year.</p></body></html>"
    )
    page = await pages.fetch_page(f"{SITE}/leave", allow_private_network=True)
    assert page.title == "Leave"
    assert "20 days a year." in page.text
    assert "x()" not in page.text


@respx.mock
async def test_fetch_page_respects_robots() -> None:
    _robots(allow=False)
    with pytest.raises(pages.PageUnavailable, match="robots"):
        await pages.fetch_page(f"{SITE}/leave", allow_private_network=True)


@respx.mock
async def test_fetch_page_checks_every_redirect() -> None:
    _robots()
    respx.get(f"{SITE}/old").respond(status_code=302, headers={"Location": "http://127.0.0.1/"})
    with pytest.raises(pages.PageUnavailable, match="private"):
        await pages.fetch_page(f"{SITE}/old", allow_private_network=False, resolve=_public)


async def _public(url: str, *, allow_private_network: bool = False) -> None:
    """Treat test hosts as public, real private addresses as private."""
    from lumen.net import BlockedAddress

    if "127.0.0.1" in url and not allow_private_network:
        raise BlockedAddress("private")


@respx.mock
async def test_fetch_page_refuses_files_that_are_not_pages() -> None:
    _robots()
    respx.get(f"{SITE}/file.zip").respond(
        content=b"PK", headers={"Content-Type": "application/zip"}
    )
    with pytest.raises(pages.PageUnavailable):
        await pages.fetch_page(f"{SITE}/file.zip", allow_private_network=True)


@respx.mock
async def test_fetch_page_failure_is_plain() -> None:
    _robots()
    respx.get(f"{SITE}/down").mock(side_effect=httpx.ConnectError("refused"))
    with pytest.raises(pages.PageUnavailable):
        await pages.fetch_page(f"{SITE}/down", allow_private_network=True)


@respx.mock
async def test_pages_are_cached_for_an_hour() -> None:
    _robots()
    route = respx.get(f"{SITE}/leave").respond(html="<p>20 days</p>")
    await pages.fetch_page(f"{SITE}/leave", allow_private_network=True)
    await pages.fetch_page(f"{SITE}/leave", allow_private_network=True)
    assert route.call_count == 1


def test_ttl_cache_expires() -> None:
    now = [0.0]
    cache: pages.TtlCache[str] = pages.TtlCache(60, clock=lambda: now[0])
    cache.put("k", "v")
    assert cache.get("k") == "v"
    now[0] = 61
    assert cache.get("k") is None


# --- Live retrieval --------------------------------------------------------------------------


def _site() -> live.LiveSite:
    return live.LiveSite(
        source_id=uuid.uuid4(), name="Docs", domains=["docs.example.test"], private_ok=True
    )


@respx.mock
async def test_retrieve_reads_pages_and_falls_back_to_snippets() -> None:
    _robots()
    respx.get(f"{SITE}/leave").respond(html="<p>Annual leave is 20 days.</p>")
    respx.get(f"{SITE}/gone").respond(status_code=404)
    seen: list[str] = []

    async def search(query: str) -> list[SearchResult]:
        seen.append(query)
        return [
            SearchResult("Leave", f"{SITE}/leave", "snippet one"),
            SearchResult("Gone", f"{SITE}/gone", "snippet two"),
            SearchResult("Other site", "https://elsewhere.test/x", "not allowed"),
        ]

    sources = await live.retrieve([_site()], "annual leave", search, first_number=3)
    assert seen == ["annual leave site:docs.example.test"]
    assert [(s.n, s.origin, s.url) for s in sources] == [
        (3, "web_page", f"{SITE}/leave"),
        (4, "web_snippet", f"{SITE}/gone"),
    ]
    assert "20 days" in sources[0].text
    assert sources[1].text == "snippet two"


async def test_retrieve_answers_are_cached_per_audience() -> None:
    calls = 0

    async def search(query: str) -> list[SearchResult]:
        nonlocal calls
        calls += 1
        return []

    site = _site()
    await live.retrieve([site], "q", search, first_number=1, audience="a")
    await live.retrieve([site], "q", search, first_number=1, audience="a")
    await live.retrieve([site], "q", search, first_number=1, audience="b")
    assert calls == 2


# --- Multi-URL research ----------------------------------------------------------------------


def test_find_urls_dedupes_trims_and_limits() -> None:
    text = (
        "Compare https://a.test/x, https://b.test/y. and https://a.test/x "
        "(https://c.test) https://d.test https://e.test https://f.test ftp://g.test"
    )
    assert research.find_urls(text) == [
        "https://a.test/x",
        "https://b.test/y",
        "https://c.test",
        "https://d.test",
        "https://e.test",
    ]


@respx.mock
async def test_research_reads_each_url_and_lists_failures() -> None:
    _robots()
    respx.get(f"{SITE}/a").respond(html="<title>A</title><p>Price is 10.</p>")
    respx.get(f"{SITE}/b").respond(status_code=500)
    found = await research.read_urls(
        [f"{SITE}/a", f"{SITE}/b"], "price", first_number=1, resolve=_public
    )
    assert [(s.n, s.title, s.origin) for s in found.sources] == [(1, "A", "web_page")]
    assert found.failed == [f"{SITE}/b"]
    assert f"{SITE}/b" in research.research_rules(found)
