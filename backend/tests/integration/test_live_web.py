"""Live web answers and multi-URL research in a real chat turn (pilot parts C2, C3).

Real Postgres, the real app and the fake model (fixtures from test_admin_api and
test_conversations_api); the web search provider and pages are recorded with respx."""

# The `env` fixture is imported from test_admin_api and used as an argument.
# ruff: noqa: F811

from __future__ import annotations

import json
from typing import Any

import pytest
import respx
from fastapi.testclient import TestClient

from lumen.access.principals import forget
from lumen.ids import uuid7
from lumen.net import BlockedAddress
from lumen.websearch import live, pages, service

from .test_admin_api import env, query, sign_in  # noqa: F401 (fixture)
from .test_conversations_api import add_document_sync, add_model, new_conversation, send

SEARX = "http://searx.test"
SITE = "http://docs.example.test"
PAGE = f"{SITE}/leave"


def add_live_site(dsn: str, access: list[str]) -> None:
    config = {
        "mode": "live",
        "start_urls": [f"{SITE}/"],
        "allowed_domains": ["docs.example.test"],
        "allow_private_network": True,
    }
    query(
        dsn,
        "INSERT INTO connectors (id, type, name, config, default_access) "
        "VALUES ($1, 'website', 'Docs', $2::jsonb, $3)",
        uuid7(),
        json.dumps(config),
        access,
    )


def add_searx(dsn: str) -> None:
    query(
        dsn,
        "INSERT INTO web_providers (id, kind, name, config) VALUES ($1, 'searxng', 'Searx', $2)",
        uuid7(),
        json.dumps({"endpoint": SEARX, "allow_private_network": True}),
    )


@pytest.fixture
def user(env: dict[str, Any]) -> TestClient:
    forget()
    pages.PAGE_CACHE.clear()
    pages._ROBOTS.clear()
    live.ANSWER_CACHE.clear()
    service.BREAKER.reset()
    add_model(env["dsn"], reply="Leave is 20 days [2].")
    add_document_sync(env["dsn"], "Leave policy", "Employees get annual leave.", ["everyone"])
    add_searx(env["dsn"])
    return sign_in(env["client"], "user@example.com")


def _mock_web(router: respx.MockRouter) -> respx.Route:
    search = router.get(f"{SEARX}/search").respond(
        json={"results": [{"title": "Leave", "url": PAGE, "content": "Leave snippet"}]}
    )
    router.get(f"{SITE}/robots.txt").respond(text="User-agent: *\nAllow: /\n")
    router.get(PAGE).respond(html="<title>Leave</title><p>Annual leave is 20 days.</p>")
    return search


def test_live_source_answers_from_the_web_with_a_page_citation(
    user: TestClient, env: dict[str, Any]
) -> None:
    add_live_site(env["dsn"], ["everyone"])
    with respx.mock(assert_all_called=False) as router:
        search = _mock_web(router)
        stream = send(user, new_conversation(user), "How many days of annual leave?")
    assert search.call_count == 1
    assert "site:docs.example.test" in search.calls[0].request.url.params["q"]
    statuses = [data["text"] for name, data in stream if name == "status"]
    assert "Searching the web" in statuses
    citations = dict(stream)["citations"]
    assert citations[0]["origin"] == "web_page"
    assert citations[0]["url"] == PAGE
    assert "20 days" in citations[0]["snippet"]
    # Nothing from the page is stored: the saved citation keeps only title and address.
    rows = query(env["dsn"], "SELECT count(*) AS n FROM chunks")
    assert rows[0]["n"] == 1  # the knowledge document only
    used = query(env["dsn"], "SELECT calls FROM web_provider_usage_daily")
    assert used[0]["calls"] == 1


def test_live_source_outside_the_audience_is_not_used(
    user: TestClient, env: dict[str, Any]
) -> None:
    add_live_site(env["dsn"], ["role:finance"])
    with respx.mock(assert_all_called=False) as router:
        search = _mock_web(router)
        stream = send(user, new_conversation(user), "How many days of annual leave?")
    assert search.call_count == 0
    assert all(c.get("origin") != "web_page" for c in dict(stream)["citations"])


async def _test_hosts_are_public(url: str, *, allow_private_network: bool = False) -> None:
    if "127.0.0.1" in url and not allow_private_network:
        raise BlockedAddress("private")


def test_research_reads_links_in_the_message(
    user: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("lumen.websearch.research.check_public_url", _test_hosts_are_public)
    with respx.mock(assert_all_called=False) as router:
        _mock_web(router)
        stream = send(user, new_conversation(user), f"What does {PAGE} say about leave?")
    statuses = [data["text"] for name, data in stream if name == "status"]
    assert "Reading 1 link" in statuses
    citations = dict(stream)["citations"]
    assert citations[0]["origin"] == "web_page"
    assert citations[0]["url"] == PAGE
