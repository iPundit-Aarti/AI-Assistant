"""AI models in the portal (task 6.2, DESIGN §12, §17.3): providers with encrypted
credentials, profiles, the Test button, the default profile, usage and Ollama.

Check: switching the default profile changes the model in the next chat's `start` event.
Real Postgres and the real app with the fake model (fixtures from test_admin_api)."""

# The `env` fixture is imported from test_admin_api and used as an argument.
# ruff: noqa: F811

from __future__ import annotations

import json
from datetime import date
from typing import Any

import httpx
import pytest
import respx
from fastapi.testclient import TestClient

from lumen.access.principals import forget

from .test_admin_api import env, query, sign_in, work  # noqa: F401 (fixture)
from .test_conversations_api import UNDERSTANDING, new_conversation, send

OLLAMA = "http://ollama.test:11434"


def fake_provider(admin: TestClient, name: str = "Fake", **config: Any) -> dict[str, Any]:
    body = {
        "kind": "fake",
        "name": name,
        "config": {"reply": "A fake answer.", "json": json.dumps(UNDERSTANDING), **config},
    }
    response = admin.post("/api/admin/models/providers", json=body)
    assert response.status_code == 201, response.text
    return response.json()


def profile(admin: TestClient, name: str, chat: str, **extra: Any) -> dict[str, Any]:
    body = {"name": name, "chat_model": chat, "helper_model": "Fake:fake/helper", **extra}
    response = admin.post("/api/admin/models/profiles", json=body)
    assert response.status_code == 201, response.text
    return response.json()


def audit_rows(dsn: str, prefix: str) -> list[Any]:
    return query(
        dsn,
        "SELECT action, target, details FROM audit_log WHERE action LIKE $1 ORDER BY id",
        f"{prefix}%",
    )


@pytest.fixture
def admin(env: dict[str, Any]) -> TestClient:
    forget()
    return sign_in(env["client"], "admin@example.com")


# --- Check: switching the default profile changes the next chat's model -----------------------


def test_check_switching_the_default_changes_the_model_in_the_next_start_event(
    admin: TestClient, env: dict[str, Any]
) -> None:
    fake_provider(admin)
    first = profile(admin, "Everyday", "Fake:fake/chat-a")
    second = profile(admin, "Careful", "Fake:fake/chat-b")
    assert first["is_default"] is True  # the first profile becomes the default
    assert second["is_default"] is False

    user = sign_in(env["client"], "user@example.com")
    conversation_id = new_conversation(user)
    name, start = send(user, conversation_id, "Hello?")[0]
    assert name == "start"
    assert start["model"] == "Fake:fake/chat-a"

    admin = sign_in(env["client"], "admin@example.com")
    response = admin.post(f"/api/admin/models/profiles/{second['id']}/default")
    assert response.status_code == 200, response.text
    assert response.json()["is_default"] is True
    listed = admin.get("/api/admin/models/profiles").json()
    assert [(p["name"], p["is_default"]) for p in listed] == [
        ("Careful", True),
        ("Everyday", False),
    ]

    user = sign_in(env["client"], "user@example.com")
    name, start = send(user, conversation_id, "And now?")[0]
    assert name == "start"
    assert start["model"] == "Fake:fake/chat-b"
    (row,) = audit_rows(env["dsn"], "model_profile.default")
    assert json.loads(row["details"]) == {"name": "Careful"}


# --- Providers --------------------------------------------------------------------------------


def test_credentials_are_encrypted_and_never_returned(
    admin: TestClient, env: dict[str, Any]
) -> None:
    body = {
        "kind": "openai",
        "name": "OpenAI",
        "config": {"endpoint": "https://api.example.com/v1"},
        "secrets": {"api_key": "sk-very-secret-value"},
    }
    response = admin.post("/api/admin/models/providers", json=body)
    assert response.status_code == 201, response.text
    created = response.json()
    assert created["secret_names"] == ["api_key"]
    assert "sk-very-secret-value" not in response.text
    assert "sk-very-secret-value" not in admin.get("/api/admin/models/providers").text
    (row,) = query(env["dsn"], "SELECT secrets_enc FROM model_providers")
    assert b"sk-very-secret-value" not in bytes(row["secrets_enc"])
    for record in audit_rows(env["dsn"], "model_provider."):
        assert "sk-very" not in str(record["details"])

    # Leaving `secrets` out keeps them; an empty object removes them.
    keep = {k: v for k, v in body.items() if k != "secrets"}
    kept = admin.put(f"/api/admin/models/providers/{created['id']}", json=keep).json()
    assert kept["secret_names"] == ["api_key"]
    cleared = admin.put(
        f"/api/admin/models/providers/{created['id']}", json={**keep, "secrets": {}}
    ).json()
    assert cleared["secret_names"] == []


@pytest.mark.parametrize(
    ("change", "code"),
    [
        ({"name": "Bad:name"}, 400),
        ({"config": {"unknown": "x"}}, 400),
        ({"config": {"endpoint": "ftp://x"}}, 400),
        ({"secrets": {"password": "x"}}, 400),
        ({"kind": "something"}, 422),
    ],
)
def test_provider_input_is_checked(admin: TestClient, change: dict[str, Any], code: int) -> None:
    body = {"kind": "openai", "name": "OpenAI", "config": {}, **change}
    assert admin.post("/api/admin/models/providers", json=body).status_code == code


def test_renaming_a_provider_updates_profiles_and_a_used_one_cant_be_deleted(
    admin: TestClient,
) -> None:
    provider = fake_provider(admin)
    profile(admin, "Main", "Fake:fake/chat", fallback_models=["Fake:fake/backup"])
    assert (
        admin.post("/api/admin/models/providers", json={"kind": "fake", "name": "Fake"}).status_code
        == 409
    )

    renamed = admin.put(
        f"/api/admin/models/providers/{provider['id']}",
        json={"kind": "fake", "name": "Renamed", "config": provider["config"]},
    )
    assert renamed.status_code == 200, renamed.text
    assert renamed.json()["used_by"] == ["Main"]
    (main,) = admin.get("/api/admin/models/profiles").json()
    assert main["chat_model"] == "Renamed:fake/chat"
    assert main["fallback_models"] == ["Renamed:fake/backup"]
    assert main["helper_model"] == "Renamed:fake/helper"

    refused = admin.delete(f"/api/admin/models/providers/{provider['id']}")
    assert refused.status_code == 409
    assert refused.json()["details"]["profiles"] == ["Main"]


# --- Profiles ---------------------------------------------------------------------------------


def test_profile_models_must_name_an_existing_provider(admin: TestClient) -> None:
    fake_provider(admin)
    for chat in ("Nobody:gpt-4o", "no-provider-part"):
        response = admin.post(
            "/api/admin/models/profiles",
            json={"name": "X", "chat_model": chat, "helper_model": "Fake:fake/helper"},
        )
        assert response.status_code == 400, chat


def test_the_default_profile_cant_be_deleted(admin: TestClient) -> None:
    fake_provider(admin)
    first = profile(admin, "First", "Fake:fake/chat")
    second = profile(admin, "Second", "Fake:fake/chat")
    assert admin.delete(f"/api/admin/models/profiles/{first['id']}").status_code == 409
    assert admin.delete(f"/api/admin/models/profiles/{second['id']}").status_code == 204
    assert [p["name"] for p in admin.get("/api/admin/models/profiles").json()] == ["First"]


def test_test_button_stores_capabilities_and_a_model_change_clears_them(
    admin: TestClient, env: dict[str, Any]
) -> None:
    fake_provider(admin, context_window=32768)
    main = profile(admin, "Main", "Fake:fake/chat")
    response = admin.post(f"/api/admin/models/profiles/{main['id']}/test")
    assert response.status_code == 200, response.text
    capabilities = response.json()["capabilities"]
    assert capabilities["chat"] is True
    assert capabilities["tools"] is True  # the fake model calls the tool it is asked to
    assert capabilities["vision"] is False  # only a `vision` fake model accepts images
    assert capabilities["context_window"] == 32768
    (row,) = audit_rows(env["dsn"], "model_profile.test")
    assert json.loads(row["details"]) == {"chat": True, "tools": True, "vision": False}

    same_models = {
        "name": "Main",
        "chat_model": "Fake:fake/chat",
        "helper_model": "Fake:fake/helper",
        "temperature": 0.5,
    }
    kept = admin.put(f"/api/admin/models/profiles/{main['id']}", json=same_models).json()
    assert kept["capabilities"]["chat"] is True
    assert kept["temperature"] == 0.5
    changed = admin.put(
        f"/api/admin/models/profiles/{main['id']}",
        json={**same_models, "chat_model": "Fake:fake/other"},
    ).json()
    assert changed["capabilities"] == {}


def test_a_failing_model_is_reported_by_the_test(admin: TestClient) -> None:
    fake_provider(admin)
    broken = profile(admin, "Broken", "Fake:fake/auth-error")
    capabilities = admin.post(f"/api/admin/models/profiles/{broken['id']}/test").json()[
        "capabilities"
    ]
    assert capabilities["chat"] is False
    assert capabilities["errors"]  # error types only, never credentials or text


# --- Usage --------------------------------------------------------------------------------------


def test_usage_sums_per_model(admin: TestClient, env: dict[str, Any]) -> None:
    today = date.today()
    for model, calls, cost, unpriced in (("A:x", 3, 0.5, 0), ("B:y", 2, 0, 2)):
        query(
            env["dsn"],
            "INSERT INTO model_usage_daily (day, model, calls, tokens_in, tokens_out, cost_usd, "
            "unpriced_calls) "
            "VALUES ((now() AT TIME ZONE 'UTC')::date, $1, $2, 100, 50, $3::float8, $4)",
            model,
            calls,
            cost,
            unpriced,
        )
    query(
        env["dsn"],
        "INSERT INTO model_usage_daily (day, model, calls, cost_usd) "
        "VALUES ((now() AT TIME ZONE 'UTC')::date - 400, 'A:x', 9, 9)",
    )
    usage = admin.get("/api/admin/models/usage", params={"days": 30}).json()
    assert abs((date.fromisoformat(usage["since"]) - today).days) <= 30
    assert [t["model"] for t in usage["totals"]] == ["A:x", "B:y"]
    assert usage["totals"][0]["calls"] == 3  # the old row is outside the 30 days
    assert usage["cost_usd"] == 0.5
    assert usage["unpriced_calls"] == 2


# --- Ollama -------------------------------------------------------------------------------------


def ollama_provider(admin: TestClient) -> dict[str, Any]:
    response = admin.post(
        "/api/admin/models/providers",
        json={"kind": "ollama", "name": "Local", "config": {"endpoint": OLLAMA}},
    )
    assert response.status_code == 201, response.text
    return response.json()


def test_ollama_lists_installed_models(admin: TestClient) -> None:
    provider = ollama_provider(admin)
    with respx.mock:
        respx.get(f"{OLLAMA}/api/tags").respond(
            json={
                "models": [
                    {"name": "qwen3:4b", "size": 2500000000, "modified_at": "2026-12-01T10:00:00Z"}
                ]
            }
        )
        status = admin.get("/api/admin/models/ollama", params={"provider_id": provider["id"]})
    assert status.status_code == 200, status.text
    data = status.json()
    assert data["reachable"] is True
    assert data["base_url"] == OLLAMA
    assert data["models"][0]["name"] == "qwen3:4b"
    assert data["models"][0]["litellm_model"] == "ollama_chat/qwen3:4b"


def test_ollama_not_running_is_reported(admin: TestClient) -> None:
    provider = ollama_provider(admin)
    with respx.mock:
        respx.get(f"{OLLAMA}/api/tags").mock(side_effect=httpx.ConnectError("refused"))
        data = admin.get("/api/admin/models/ollama", params={"provider_id": provider["id"]}).json()
    assert data["reachable"] is False
    assert data["models"] == []


def test_ollama_download_runs_as_a_job_with_progress(
    admin: TestClient, env: dict[str, Any]
) -> None:
    provider = ollama_provider(admin)
    started = admin.post(
        "/api/admin/models/ollama/pull", json={"provider_id": provider["id"], "model": "qwen3:4b"}
    )
    assert started.status_code == 202, started.text
    assert started.json()["status"] == "queued"
    again = admin.post(
        "/api/admin/models/ollama/pull", json={"provider_id": provider["id"], "model": "qwen3:4b"}
    )
    assert again.status_code == 409  # already being downloaded

    progress = "\n".join(
        json.dumps(line)
        for line in (
            {"status": "pulling manifest"},
            {"status": "downloading", "digest": "sha256:1", "total": 100, "completed": 40},
            {"status": "downloading", "digest": "sha256:1", "total": 100, "completed": 100},
            {"status": "success"},
        )
    )
    with respx.mock(assert_all_called=False) as router:
        pull = router.post(f"{OLLAMA}/api/pull").respond(content=progress.encode())
        router.get(f"{OLLAMA}/api/tags").respond(json={"models": []})
        work(env)
        data = admin.get("/api/admin/models/ollama", params={"provider_id": provider["id"]}).json()
    assert json.loads(pull.calls[0].request.content) == {"model": "qwen3:4b", "stream": True}
    (job,) = data["pulls"]
    assert job["status"] == "done"
    assert job["progress"] == "success"
    assert (job["completed"], job["total"]) == (100, 100)
    assert [r["action"] for r in audit_rows(env["dsn"], "ollama.")] == ["ollama.pull"]


def test_ollama_download_refuses_bad_names_and_other_providers(admin: TestClient) -> None:
    fake = fake_provider(admin)
    bad = admin.post("/api/admin/models/ollama/pull", json={"model": "qwen3; rm -rf /"})
    assert bad.status_code == 422
    other = admin.post(
        "/api/admin/models/ollama/pull", json={"provider_id": fake["id"], "model": "qwen3:4b"}
    )
    assert other.status_code == 400
