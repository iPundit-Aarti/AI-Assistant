"""Web search providers in the portal (pilot part C1): add, change and delete providers
with encrypted keys, the Test button, daily quota counting and the circuit breaker state.
Real Postgres and the real app (fixtures from test_admin_api); provider calls are recorded
with respx."""

# The `env` fixture is imported from test_admin_api and used as an argument.
# ruff: noqa: F811

from __future__ import annotations

from datetime import date
from typing import Any

import asyncpg
import pytest
import respx
from fastapi.testclient import TestClient

from lumen.access.principals import forget
from lumen.crypto.box import load_box
from lumen.websearch import service
from lumen.websearch.providers import SERPER_URL

from .test_admin_api import env, query, sign_in  # noqa: F401 (fixture)

SEARX = "http://searx.test"
BASE = "/api/admin/web-providers"


@pytest.fixture
def admin(env: dict[str, Any]) -> TestClient:
    forget()
    service.BREAKER.reset()
    return sign_in(env["client"], "admin@example.com")


def add(admin: TestClient, **body: Any) -> dict[str, Any]:
    payload = {
        "kind": "searxng",
        "name": "Searx",
        "config": {"endpoint": SEARX, "allow_private_network": True},
        **body,
    }
    response = admin.post(BASE, json=payload)
    assert response.status_code == 201, response.text
    return response.json()


def test_add_list_and_keys_are_never_returned(admin: TestClient, env: dict[str, Any]) -> None:
    created = add(admin, kind="serper", name="Serper", config={}, secrets={"api_key": "k-1"})
    assert created["secret_names"] == ["api_key"]
    assert "k-1" not in str(created)
    listed = admin.get(BASE).json()
    assert [p["name"] for p in listed] == ["Serper"]
    assert listed[0]["enabled"] is True
    assert listed[0]["breaker"] == "closed"
    assert listed[0]["used_today"] == 0
    stored = query(env["dsn"], "SELECT secrets_enc FROM web_providers")[0]["secrets_enc"]
    assert b"k-1" not in bytes(stored)
    actions = [r["action"] for r in query(env["dsn"], "SELECT action FROM audit_log")]
    assert "web_provider.create" in actions


def test_hosted_kind_needs_a_key_and_self_hosted_needs_an_endpoint(admin: TestClient) -> None:
    response = admin.post(BASE, json={"kind": "serper", "name": "S", "config": {}})
    assert response.status_code == 400
    assert response.json()["code"] == "invalid_web_provider"
    response = admin.post(BASE, json={"kind": "searxng", "name": "S", "config": {}})
    assert response.status_code == 400
    response = admin.post(
        BASE, json={"kind": "custom", "name": "C", "config": {"endpoint": "ftp://x.test"}}
    )
    assert response.status_code == 400


def test_bad_settings_are_refused(admin: TestClient) -> None:
    response = admin.post(BASE, json={**_searx(), "config": {"endpoint": SEARX, "nope": 1}})
    assert response.status_code == 400
    response = admin.post(BASE, json={**_searx(), "daily_limit": -1})
    assert response.status_code == 422


def _searx() -> dict[str, Any]:
    return {"kind": "searxng", "name": "Searx"}


def test_duplicate_name_conflicts(admin: TestClient) -> None:
    add(admin)
    response = admin.post(BASE, json={**_searx(), "config": {"endpoint": SEARX}})
    assert response.status_code == 409


def test_update_keeps_saved_keys_unless_given(admin: TestClient, env: dict[str, Any]) -> None:
    created = add(admin, kind="serper", name="Serper", config={}, secrets={"api_key": "k-1"})
    body = {"kind": "serper", "name": "Serper 2", "config": {}, "priority": 5, "enabled": False}
    updated = admin.put(f"{BASE}/{created['id']}", json=body).json()
    assert updated["name"] == "Serper 2"
    assert updated["priority"] == 5
    assert updated["enabled"] is False
    assert updated["secret_names"] == ["api_key"]
    removed = admin.put(f"{BASE}/{created['id']}", json={**body, "secrets": {}})
    assert removed.status_code == 400  # a hosted provider can't be left without a key


def test_delete_removes_provider_and_usage(admin: TestClient, env: dict[str, Any]) -> None:
    created = add(admin)
    with respx.mock:
        respx.get(f"{SEARX}/search").respond(json={"results": []})
        admin.post(f"{BASE}/{created['id']}/test", json={"query": "hello"})
    assert admin.delete(f"{BASE}/{created['id']}").status_code == 204
    assert admin.get(BASE).json() == []
    assert query(env["dsn"], "SELECT * FROM web_provider_usage_daily") == []
    assert admin.delete(f"{BASE}/{created['id']}").status_code == 404


def test_test_button_reports_results_and_counts_usage(
    admin: TestClient, env: dict[str, Any]
) -> None:
    created = add(admin)
    with respx.mock:
        respx.get(f"{SEARX}/search").respond(
            json={"results": [{"title": "A", "url": "https://a.test", "content": "x"}]}
        )
        result = admin.post(f"{BASE}/{created['id']}/test", json={"query": "hello"}).json()
    assert result["ok"] is True
    assert result["results"] == [{"title": "A", "url": "https://a.test"}]
    rows = query(env["dsn"], "SELECT day, calls, failures FROM web_provider_usage_daily")
    assert (rows[0]["day"], rows[0]["calls"], rows[0]["failures"]) == (date.today(), 1, 0)
    assert admin.get(BASE).json()[0]["used_today"] == 1


def test_test_button_reports_a_plain_failure(admin: TestClient, env: dict[str, Any]) -> None:
    created = add(admin, kind="serper", name="Serper", config={}, secrets={"api_key": "k-1"})
    with respx.mock:
        respx.post(SERPER_URL).respond(status_code=403)
        result = admin.post(f"{BASE}/{created['id']}/test", json={"query": "hello"}).json()
    assert result["ok"] is False
    assert "403" in result["message"]
    assert "k-1" not in result["message"]
    rows = query(env["dsn"], "SELECT calls, failures FROM web_provider_usage_daily")
    assert (rows[0]["calls"], rows[0]["failures"]) == (1, 1)


def test_daily_limit_is_enforced(admin: TestClient) -> None:
    created = add(admin, daily_limit=1)
    with respx.mock:
        respx.get(f"{SEARX}/search").respond(json={"results": []})
        first = admin.post(f"{BASE}/{created['id']}/test", json={"query": "a"}).json()
        second = admin.post(f"{BASE}/{created['id']}/test", json={"query": "b"}).json()
    assert first["ok"] is True
    assert second["ok"] is False
    assert "limit" in second["message"]


async def test_search_falls_through_providers_in_priority_order(
    admin: TestClient, env: dict[str, Any]
) -> None:
    add(admin, kind="serper", name="First", config={}, secrets={"api_key": "k"}, priority=1)
    add(admin, name="Second", priority=2)
    add(admin, name="Off", priority=0, enabled=False, config={"endpoint": "http://off.test"})
    conn = await asyncpg.connect(env["dsn"])
    try:
        box = await load_box(conn, env["settings"])
        with respx.mock:
            respx.post(SERPER_URL).respond(status_code=500)
            respx.get(f"{SEARX}/search").respond(
                json={"results": [{"title": "B", "url": "https://b.test", "content": ""}]}
            )
            outcome = await service.search(conn, box, "q", limit=5)
    finally:
        await conn.close()
    assert outcome is not None
    assert outcome.provider == "Second"
    assert [r.url for r in outcome.results] == ["https://b.test"]


def test_non_admin_is_refused(env: dict[str, Any]) -> None:
    user = sign_in(env["client"], "user@example.com")
    assert user.get(BASE).status_code == 403
