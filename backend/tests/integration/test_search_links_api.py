"""Search a website too, through the API (pilot, 2026-12-24): admins add a Search link
source like any other (no sync, no schedule); each step needs an open card tied to the
person and the conversation; the link is built by the server; personal data is refused;
the audit log holds only the source, the event and the person; and no request ever
reaches the site (respx)."""

from __future__ import annotations

import json
import uuid
from collections.abc import Iterator
from typing import Any

import pytest
import respx
from fastapi.testclient import TestClient
from structlog.testing import capture_logs

from lumen.searchlinks.offers import OFFERS, Offer
from tests.integration.test_admin_api import query, sign_in
from tests.unit.test_search_links import EXAMPLE, HEXAGON, SITE, hexagon, settings

pytest_plugins = ("tests.integration.test_admin_api",)

BASE = "/api/search-links"
HEXAGON_PICKS = {
    "PPMProduct": ["Aspect Pressure Vessel", "Attune APM"],
    "PPMCategory_custom": ["Connectors & Integration"],
    "Version_APM": ["Q3 2026"],
    "ft:lastEdition": ["last_year"],
}


@pytest.fixture(autouse=True)
def _no_open_cards() -> Iterator[None]:
    OFFERS.clear()
    yield
    OFFERS.clear()


@pytest.fixture
def no_network() -> Iterator[Any]:
    """Every outgoing request fails the test; the sites' routes must never be called."""
    with respx.mock(assert_all_called=False) as router:
        sites = [router.route(host=SITE), router.route(host="docs.hexagonppm.com")]
        yield sites
        assert not any(site.called for site in sites)


def add_source(admin: TestClient, name: str, access: list[str], config: Any = None) -> str:
    response = admin.post(
        "/api/admin/sources",
        json={
            "type": "search_link",
            "name": name,
            "config": config if config is not None else settings(),
            "default_access": access,
        },
    )
    assert response.status_code == 201, response.text
    return str(response.json()["id"])


def open_card(
    env: dict[str, Any], client: TestClient, question: str, source_ids: list[str]
) -> tuple[str, Offer]:
    """A conversation of the signed-in user and an open card in it."""
    conversation = uuid.UUID(client.post("/api/conversations", json={}).json()["id"])
    sql = "SELECT user_id FROM conversations WHERE id = $1"
    user_id = query(env["dsn"], sql, conversation)[0]["user_id"]
    offer = OFFERS.create(
        user_id,
        conversation,
        question,
        "2d symbols",
        [uuid.UUID(s) for s in source_ids],
        prominent=True,
    )
    return str(conversation), offer


def test_admin_adds_a_source_that_never_syncs(
    admin: TestClient, env: dict[str, Any], no_network: Any
) -> None:
    source_id = add_source(
        admin, "Manuals", ["everyone"], settings(approved_domains=["https://Docs.Example.com/"])
    )
    (row,) = query(env["dsn"], "SELECT * FROM connectors WHERE type = 'search_link'")
    config = row["config"]
    assert (json.loads(config) if isinstance(config, str) else config)["approved_domains"] == [SITE]
    types = {t["type"]: t for t in admin.get("/api/admin/connector-types").json()}
    assert types["search_link"]["can_sync"] is False
    assert admin.post(f"/api/admin/sources/{source_id}/sync").status_code == 409
    assert not query(env["dsn"], "SELECT 1 FROM jobs WHERE kind = 'sync_connector'")
    scheduled = admin.post(
        "/api/admin/sources",
        json={"type": "search_link", "name": "S", "config": settings(), "schedule": "0 3 * * *"},
    )
    assert scheduled.json()["code"] == "invalid_schedule"
    assert admin.post(f"/api/admin/sources/{source_id}/test").json()["ok"] is True


def test_unsafe_settings_are_refused(admin: TestClient) -> None:
    for overrides in (
        {"url_template": f"http://{SITE}/search?q={{query}}"},
        {"url_template": "https://evil.example.net/search?q={query}"},
    ):
        response = admin.post(
            "/api/admin/sources",
            json={"type": "search_link", "name": "X", "config": settings(**overrides)},
        )
        assert response.json()["code"] == "invalid_settings", response.text


def test_people_see_only_sources_for_their_audience(admin: TestClient, env: dict[str, Any]) -> None:
    everyone = add_source(admin, "Manuals", ["everyone"])
    finance = add_source(admin, "Finance portal", ["role:finance"])
    user = sign_in(env["client"], "user@example.com")
    assert [s["id"] for s in user.get(BASE).json()] == [everyone]

    conversation, offer = open_card(env, user, "q", [everyone, finance])
    card = user.post(
        f"{BASE}/offers/{offer.id}/card",
        json={"conversation_id": conversation, "source_id": finance},
    )
    assert card.status_code == 404  # on the card, but outside the person's audience


def test_hexagon_card_and_link(admin: TestClient, env: dict[str, Any], no_network: Any) -> None:
    source_id = add_source(admin, "Hexagon docs", ["everyone"], hexagon().model_dump())
    user = sign_in(env["client"], "user@example.com")
    conversation, offer = open_card(env, user, "give 2d symbols info for smart 3d", [source_id])
    ref = {"conversation_id": conversation, "source_id": source_id}

    card = user.post(f"{BASE}/offers/{offer.id}/card", json=ref).json()
    assert card["query"] == "2d symbols"
    assert card["notice"] == "This text will be sent to Hexagon docs when the link opens."
    selected = {f["key"]: f["selected"] for f in card["filters"]}
    assert selected["PPMProduct"] == ["Intergraph Smart 3D"]
    assert selected["Version_APM"] == []  # "Any"

    link = user.post(
        f"{BASE}/offers/{offer.id}/link",
        json={**ref, "query": "2d symbols", "selections": HEXAGON_PICKS},
    )
    assert link.json() == {"url": HEXAGON}
    any_link = user.post(f"{BASE}/offers/{offer.id}/link", json={**ref, "query": "2d symbols"})
    assert any_link.json()["url"].endswith("?query=2d+symbols&content-lang=en-US")
    assert user.post(f"{BASE}/offers/{offer.id}/opened", json=ref).status_code == 204


def test_server_refuses_personal_data(admin: TestClient, env: dict[str, Any]) -> None:
    source_id = add_source(admin, "Manuals", ["everyone"])
    user = sign_in(env["client"], "user@example.com")
    conversation, offer = open_card(env, user, "q", [source_id])
    ref = {"conversation_id": conversation, "source_id": source_id}
    for topic in ("Alice Smith pipes", "jane.doe@example.com", "employee EMP-20441"):
        refused = user.post(f"{BASE}/offers/{offer.id}/link", json={**ref, "query": topic})
        assert refused.status_code == 422
        assert refused.json()["code"] == "search_link_personal_data"
        assert topic not in refused.text


def test_another_users_or_expired_card_is_rejected(admin: TestClient, env: dict[str, Any]) -> None:
    source_id = add_source(admin, "Manuals", ["everyone"])
    conversation, offer = open_card(env, admin, "q", [source_id])  # the admin's card
    ref = {"conversation_id": conversation, "source_id": source_id}
    user = sign_in(env["client"], "user@example.com")
    stolen = user.post(f"{BASE}/offers/{offer.id}/link", json={**ref, "query": "x"})
    assert stolen.status_code == 404 and stolen.json()["code"] == "search_card_expired"

    own_conversation, own = open_card(env, user, "q", [source_id])
    own.expires_at = 0
    expired = user.post(
        f"{BASE}/offers/{own.id}/card",
        json={"conversation_id": own_conversation, "source_id": source_id},
    )
    assert expired.status_code == 404


def test_two_dismissals_turn_offers_off(admin: TestClient, env: dict[str, Any]) -> None:
    source_id = add_source(admin, "Manuals", ["everyone"])
    user = sign_in(env["client"], "user@example.com")
    conversation, first = open_card(env, user, "first", [source_id])
    body = {"conversation_id": conversation}
    assert user.post(f"{BASE}/offers/{first.id}/dismiss", json=body).json() == {"offers_off": False}
    assert user.post(f"{BASE}/offers/{first.id}/dismiss", json=body).status_code == 404
    second = OFFERS.create(
        first.user_id, first.conversation_id, "second", "", first.source_ids, prominent=False
    )
    assert user.post(f"{BASE}/offers/{second.id}/dismiss", json=body).json() == {"offers_off": True}
    (row,) = query(
        env["dsn"],
        "SELECT search_offers_off FROM conversations WHERE id = $1",
        uuid.UUID(conversation),
    )
    assert row["search_offers_off"] is True


def test_typed_shortcuts(admin: TestClient, env: dict[str, Any]) -> None:
    source_id = add_source(admin, "Hexagon docs", ["everyone"], hexagon().model_dump())
    user = sign_in(env["client"], "user@example.com")
    conversation, offer = open_card(env, user, "q", [source_id])

    def shortcut(text: str, offer_id: str | None = None) -> Any:
        body = {"conversation_id": conversation, "text": text, "offer_id": offer_id}
        response = user.post(f"{BASE}/shortcut", json=body)
        assert response.status_code == 200, response.text
        return response.json()

    assert shortcut("yes")["offer"] is None  # no card open in the request
    assert shortcut("Yes", offer.id)["offer"]["offer_id"] == offer.id
    assert shortcut("search online", offer.id)["offer"]["sources"][0]["name"] == "Hexagon docs"
    by_name = shortcut("search on hexagon docs")
    assert by_name["source_id"] == source_id and by_name["offer"]
    assert shortcut("search on nowhere")["offer"] is None
    assert shortcut("what is a pipe")["offer"] is None


def test_audit_and_logs_hold_no_search_text(
    admin: TestClient, env: dict[str, Any], no_network: Any
) -> None:
    source_id = add_source(admin, "Hexagon docs", ["everyone"], hexagon().model_dump())
    user = sign_in(env["client"], "user@example.com")
    conversation, offer = open_card(env, user, "confidential 2d symbols", [source_id])
    ref = {"conversation_id": conversation, "source_id": source_id}
    with capture_logs() as logs:
        user.post(f"{BASE}/offers/{offer.id}/card", json=ref)
        user.post(
            f"{BASE}/offers/{offer.id}/link",
            json={**ref, "query": "confidential symbols", "selections": HEXAGON_PICKS},
        )
        user.post(f"{BASE}/offers/{offer.id}/opened", json=ref)
        user.post(f"{BASE}/offers/{offer.id}/dismiss", json={"conversation_id": conversation})

    rows = query(
        env["dsn"],
        "SELECT actor_id, action, target, details::text AS details FROM audit_log "
        "WHERE action LIKE 'search_link.%' ORDER BY created_at",
    )
    assert [r["action"] for r in rows] == [
        "search_link.built",
        "search_link.opened",
        "search_link.dismissed",
    ]
    for row in rows:
        assert row["actor_id"] == env["users"]["user@example.com"]
        assert row["target"] in (f"source:{source_id}", None)
        assert row["details"] == "{}"
    every_row = query(env["dsn"], "SELECT * FROM audit_log")
    dumped = json.dumps([dict(r) for r in every_row], default=str) + json.dumps(logs, default=str)
    for secret in ("confidential", "Attune", "hexagonppm.com/search"):
        assert secret not in dumped


def test_parse_is_for_admins_and_reads_only_the_text(
    admin: TestClient, env: dict[str, Any], no_network: Any
) -> None:
    parsed = admin.post(f"{BASE}/parse", json={"url": EXAMPLE})
    assert parsed.status_code == 200, parsed.text
    assert parsed.json()["found"]["Product"] == ["Smart 3D", "SmartPlant Review"]
    assert admin.post(f"{BASE}/parse", json={"url": f"http://{SITE}/search?q=x"}).status_code == 422
    user = sign_in(env["client"], "user@example.com")
    assert user.post(f"{BASE}/parse", json={"url": EXAMPLE}).status_code == 403
