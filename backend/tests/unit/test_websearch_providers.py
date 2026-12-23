"""Web search providers (pilot part C1): each adapter turns its service's answer into plain
`SearchResult`s, failures become `ProviderError`, and the circuit breaker stops calling a
failing provider for a while. Recorded responses only (respx); no real service is called."""

from __future__ import annotations

import json

import httpx
import pytest
import respx

from lumen.websearch.breaker import Breaker
from lumen.websearch.providers import (
    FIRECRAWL_URL,
    JINA_READER_URL,
    JINA_SEARCH_URL,
    SERPER_URL,
    YOU_URL,
    ProviderConfig,
    fetcher_for,
    searcher_for,
)
from lumen.websearch.types import ProviderError

SEARX = "http://searx.test"
CUSTOM = "http://search.intranet.test/api"


def config(kind: str, **settings: object) -> ProviderConfig:
    secrets = {} if kind == "searxng" else {"api_key": "k-123"}
    return ProviderConfig(
        kind=kind,
        name=kind,
        config={"allow_private_network": True, **settings},
        secrets=secrets,
    )


@respx.mock
async def test_searxng_results() -> None:
    route = respx.get(f"{SEARX}/search").respond(
        json={"results": [{"title": "Leave", "url": "https://a.test/x", "content": "20 days"}]}
    )
    results = await searcher_for(config("searxng", endpoint=SEARX)).search("leave policy", 5)
    assert [(r.title, r.url, r.snippet) for r in results] == [
        ("Leave", "https://a.test/x", "20 days")
    ]
    assert route.calls[0].request.url.params["q"] == "leave policy"
    assert route.calls[0].request.url.params["format"] == "json"


@respx.mock
async def test_serper_sends_the_key_in_a_header() -> None:
    route = respx.post(SERPER_URL).respond(
        json={"organic": [{"title": "T", "link": "https://b.test", "snippet": "S"}]}
    )
    results = await searcher_for(config("serper")).search("q", 3)
    assert results[0].url == "https://b.test"
    request = route.calls[0].request
    assert request.headers["X-API-KEY"] == "k-123"
    assert json.loads(request.content) == {"q": "q", "num": 3}


@respx.mock
async def test_jina_search_and_reader() -> None:
    respx.get(url__startswith=JINA_SEARCH_URL).respond(
        json={"data": [{"title": "J", "url": "https://c.test", "description": "D"}]}
    )
    respx.get(f"{JINA_READER_URL}https://c.test").respond(
        json={"data": {"title": "Page", "content": "Body text"}}
    )
    provider = config("jina")
    assert (await searcher_for(provider).search("q", 5))[0].snippet == "D"
    fetcher = fetcher_for(provider)
    assert fetcher is not None
    page = await fetcher.fetch("https://c.test")
    assert (page.title, page.text) == ("Page", "Body text")


@respx.mock
async def test_you_com_results() -> None:
    respx.get(url__startswith=YOU_URL).respond(
        json={"hits": [{"title": "Y", "url": "https://d.test", "snippets": ["one", "two"]}]}
    )
    results = await searcher_for(config("you")).search("q", 5)
    assert results[0].snippet == "one two"


@respx.mock
async def test_firecrawl_search_and_scrape() -> None:
    respx.post(f"{FIRECRAWL_URL}/v1/search").respond(
        json={"data": [{"title": "F", "url": "https://e.test", "description": "D"}]}
    )
    respx.post(f"{FIRECRAWL_URL}/v1/scrape").respond(
        json={"data": {"markdown": "# Hi", "metadata": {"title": "Hi"}}}
    )
    provider = config("firecrawl")
    assert (await searcher_for(provider).search("q", 5))[0].title == "F"
    fetcher = fetcher_for(provider)
    assert fetcher is not None
    assert (await fetcher.fetch("https://e.test")).text == "# Hi"


@respx.mock
async def test_custom_provider_uses_the_documented_format() -> None:
    route = respx.get(CUSTOM).respond(
        json={"results": [{"title": "C", "url": "https://f.test", "snippet": "S"}]}
    )
    results = await searcher_for(config("custom", endpoint=CUSTOM)).search("q", 4)
    assert results[0].url == "https://f.test"
    request = route.calls[0].request
    assert request.url.params["q"] == "q"
    assert request.url.params["limit"] == "4"
    assert request.headers["Authorization"] == "Bearer k-123"


@respx.mock
async def test_results_without_a_web_address_are_dropped_and_limit_is_kept() -> None:
    respx.get(f"{SEARX}/search").respond(
        json={
            "results": [
                {"title": "bad", "url": "mailto:a@b.test"},
                {"title": "ok1", "url": "https://1.test"},
                {"title": "ok2", "url": "https://2.test"},
                {"title": "ok3", "url": "https://3.test"},
            ]
        }
    )
    results = await searcher_for(config("searxng", endpoint=SEARX)).search("q", 2)
    assert [r.title for r in results] == ["ok1", "ok2"]


@respx.mock
async def test_errors_become_provider_errors_without_the_key() -> None:
    respx.post(SERPER_URL).respond(status_code=401, json={"message": "bad key k-123"})
    with pytest.raises(ProviderError) as caught:
        await searcher_for(config("serper")).search("q", 5)
    assert "k-123" not in str(caught.value)
    assert "401" in str(caught.value)


@respx.mock
async def test_network_failure_becomes_provider_error() -> None:
    respx.get(f"{SEARX}/search").mock(side_effect=httpx.ConnectError("refused"))
    with pytest.raises(ProviderError):
        await searcher_for(config("searxng", endpoint=SEARX)).search("q", 5)


async def test_private_endpoint_is_blocked_unless_allowed() -> None:
    provider = ProviderConfig(
        kind="searxng", name="s", config={"endpoint": "http://127.0.0.1:8888"}, secrets={}
    )
    with pytest.raises(ProviderError, match="private"):
        await searcher_for(provider).search("q", 5)


def test_unknown_kind_is_refused() -> None:
    with pytest.raises(ProviderError):
        searcher_for(ProviderConfig(kind="nope", name="n", config={}, secrets={}))


def test_search_only_providers_have_no_fetcher() -> None:
    assert fetcher_for(config("serper")) is None
    assert fetcher_for(config("searxng", endpoint=SEARX)) is None


def test_breaker_opens_after_failures_and_closes_after_cooldown() -> None:
    now = [1000.0]
    breaker = Breaker(threshold=3, cooldown=60, clock=lambda: now[0])
    for _ in range(2):
        breaker.failed("p")
    assert breaker.is_open("p") is False
    breaker.failed("p")
    assert breaker.is_open("p") is True
    now[0] += 61
    assert breaker.is_open("p") is False  # one trial call is allowed again
    breaker.failed("p")
    assert breaker.is_open("p") is True  # the trial failed: open again at once
    now[0] += 61
    breaker.succeeded("p")
    assert breaker.is_open("p") is False
    assert breaker.state("p") == "closed"
