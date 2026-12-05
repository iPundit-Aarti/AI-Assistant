"""Widget settings (task 7.3, DESIGN §5.5, §16, §17.3 Widget): the look (accent colour and
window title), greeting and suggested questions, the handover switch and the AI model
profile, set on `/api/admin/widgets/{id}` and read by the widget from `GET /api/assistant`
after it signs in. Check: a changed accent colour reaches the widget on its next load."""

# The `env` fixture is imported from test_admin_api and used as an argument.
# ruff: noqa: F811

from __future__ import annotations

import json
from typing import Any

import pytest
from fastapi.testclient import TestClient

from lumen.ids import uuid7

from .test_admin_api import admin, audit_actions, env, query, sign_in  # noqa: F401 (fixtures)
from .test_conversations_api import add_document_sync, add_model, events
from .test_widget_session import as_widget, host_token, make_widget, signed_out, start


def change(admin: TestClient, widget: dict[str, Any], **fields: Any) -> Any:
    return admin.patch(f"/api/admin/widgets/{widget['id']}", json=fields)


def widget_session(env: dict[str, Any], widget: dict[str, Any]) -> dict[str, str]:
    """Sign in to the widget as user@example.com; the headers the widget then sends."""
    client = signed_out(env["client"])
    response = start(client, widget, host_token(widget))
    assert response.status_code == 201, response.text
    return as_widget(response.json()["token"])


def add_profile(dsn: str, name: str, chat_model: str) -> str:
    profile_id = uuid7()
    query(
        dsn,
        "INSERT INTO model_profiles (id, name, chat_model, helper_model, capabilities) "
        "VALUES ($1, $2, $3, 'Fake:fake/helper', $4)",
        profile_id,
        name,
        chat_model,
        json.dumps({"chat": True, "tools": False, "context_window": 32768}),
    )
    return str(profile_id)


# --- Settings are stored and returned ------------------------------------------------------


def test_new_widgets_use_the_general_settings(admin: TestClient) -> None:
    made = make_widget(admin)
    assert made["appearance"] == {"accent_color": None, "title": None}
    assert made["greeting"] is None
    assert made["suggested_questions"] == []
    assert made["handover_enabled"] is True
    assert made["model_profile_id"] is None


def test_look_greeting_questions_handover_and_profile_are_saved(
    admin: TestClient, env: dict[str, Any]
) -> None:
    made = make_widget(admin)
    profile = add_profile(env["dsn"], "Widget model", "Fake:fake/widget")
    response = change(
        admin,
        made,
        appearance={"accent_color": "#B91C1C", "title": "Help desk"},
        greeting="Hello from {company_name}.",
        suggested_questions=["How do I reset my password?", "  ", "Who approves leave?"],
        handover_enabled=False,
        model_profile_id=profile,
    )
    assert response.status_code == 200, response.text
    saved = admin.get(f"/api/admin/widgets/{made['id']}").json()
    assert saved["appearance"] == {"accent_color": "#b91c1c", "title": "Help desk"}
    assert saved["greeting"] == "Hello from {company_name}."
    assert saved["suggested_questions"] == ["How do I reset my password?", "Who approves leave?"]
    assert saved["handover_enabled"] is False
    assert saved["model_profile_id"] == profile
    # Earlier settings are kept.
    assert saved["allowed_origins"] == made["allowed_origins"]
    assert saved["auto_create_users"] is False

    details = query(
        env["dsn"], "SELECT details::text AS d FROM audit_log WHERE action = 'widget.update'"
    )
    assert "appearance" in details[-1]["d"]
    assert "Hello from" not in details[-1]["d"]  # the audit names fields, not their text


def test_settings_can_be_cleared(admin: TestClient, env: dict[str, Any]) -> None:
    made = make_widget(admin)
    profile = add_profile(env["dsn"], "Widget model", "Fake:fake/widget")
    change(admin, made, greeting="Hi.", model_profile_id=profile, suggested_questions=["Q?"])
    cleared = change(admin, made, greeting=None, model_profile_id=None, suggested_questions=[])
    assert cleared.status_code == 200, cleared.text
    body = cleared.json()
    assert body["greeting"] is None
    assert body["model_profile_id"] is None
    assert body["suggested_questions"] == []
    # A blank greeting is the general greeting too.
    assert change(admin, made, greeting="   ").json()["greeting"] is None


def test_a_null_name_or_site_list_changes_nothing(admin: TestClient) -> None:
    made = make_widget(admin)
    response = change(admin, made, name=None, allowed_origins=None, allow_anonymous=None)
    assert response.status_code == 200, response.text
    assert response.json()["name"] == made["name"]
    assert response.json()["allowed_origins"] == made["allowed_origins"]


@pytest.mark.parametrize(
    "fields",
    [
        {"appearance": {"accent_color": "red"}},
        {"appearance": {"accent_color": "#12345"}},
        {"appearance": {"accent_color": "#123456; background: url(x)"}},
        {"appearance": {"title": "x" * 61}},
        {"appearance": {"font": "Comic Sans"}},
        {"greeting": "x" * 501},
        {"suggested_questions": ["Q?"] * 5},
        {"suggested_questions": ["x" * 151]},
        {"handover": True},
    ],
)
def test_settings_are_checked(admin: TestClient, fields: dict[str, Any]) -> None:
    assert change(admin, make_widget(admin), **fields).status_code == 422


def test_an_unknown_model_profile_is_refused(admin: TestClient) -> None:
    response = change(admin, make_widget(admin), model_profile_id=str(uuid7()))
    assert response.status_code == 404


# --- The widget reads them ----------------------------------------------------------------


def test_check_a_new_accent_colour_reaches_the_widget_on_its_next_load(
    admin: TestClient, env: dict[str, Any]
) -> None:
    made = make_widget(admin)
    assert change(admin, made, appearance={"accent_color": "#b91c1c"}).status_code == 200
    headers = widget_session(env, made)
    client = env["client"]
    first = client.get("/api/assistant", headers=headers)
    assert first.status_code == 200, first.text
    assert first.json()["look"] == {"accent_color": "#b91c1c", "title": None}

    sign_in(client, "admin@example.com")
    assert change(client, made, appearance={"accent_color": "#1d4ed8"}).status_code == 200
    signed_out(client)
    # "Reload": the widget asks again and gets the new colour.
    again = client.get("/api/assistant", headers=widget_session(env, made))
    assert again.json()["look"]["accent_color"] == "#1d4ed8"


def test_the_widget_gets_its_own_greeting_questions_title_and_handover_switch(
    admin: TestClient, env: dict[str, Any]
) -> None:
    made = make_widget(admin)
    admin.put(
        "/api/admin/settings/assistant",
        json={
            "assistant_name": "Lumen",
            "company_name": "Acme",
            "greeting": "Hi, I'm {assistant_name}.",
            "suggested_questions": ["General question?"],
        },
    )
    change(
        admin,
        made,
        appearance={"title": "Help desk"},
        greeting="Welcome to {company_name} support.",
        suggested_questions=["Widget question?"],
        handover_enabled=False,
    )
    assistant = env["client"].get("/api/assistant", headers=widget_session(env, made)).json()
    assert assistant["greeting"] == "Welcome to Acme support."
    assert assistant["suggested_questions"] == ["Widget question?"]
    assert assistant["look"] == {"accent_color": None, "title": "Help desk"}
    assert assistant["handover_enabled"] is False
    assert assistant["assistant_name"] == "Lumen"


def test_a_widget_without_its_own_greeting_uses_the_general_one(
    admin: TestClient, env: dict[str, Any]
) -> None:
    made = make_widget(admin)
    admin.put(
        "/api/admin/settings/assistant",
        json={
            "assistant_name": "Lumen",
            "company_name": "Acme",
            "greeting": "Hi, I'm {assistant_name}.",
            "suggested_questions": ["General question?"],
        },
    )
    assistant = env["client"].get("/api/assistant", headers=widget_session(env, made)).json()
    assert assistant["greeting"] == "Hi, I'm Lumen."
    assert assistant["suggested_questions"] == ["General question?"]
    assert assistant["handover_enabled"] is True


def test_the_web_app_has_no_widget_look(env: dict[str, Any]) -> None:
    client = sign_in(env["client"], "user@example.com")
    assistant = client.get("/api/assistant").json()
    assert assistant["look"] is None
    assert assistant["handover_enabled"] is True


def test_widget_conversations_use_the_widgets_model_profile(
    admin: TestClient, env: dict[str, Any]
) -> None:
    dsn = env["dsn"]
    add_model(dsn)
    add_document_sync(dsn, "Leave policy", "Employees get 20 days of annual leave.", ["everyone"])
    made = make_widget(admin)
    profile = add_profile(dsn, "Widget model", "Fake:fake/widget")
    change(admin, made, model_profile_id=profile)
    headers = widget_session(env, made)
    client = env["client"]

    def first_model() -> str:
        conversation = client.post("/api/conversations", json={}, headers=headers).json()["id"]
        answer = client.post(
            f"/api/conversations/{conversation}/messages",
            json={"text": "How much leave do I get?"},
            headers=headers,
        )
        assert answer.status_code == 200, answer.text
        streamed = events(answer.text)
        assert streamed[-1][0] == "done", streamed
        return str(streamed[0][1]["model"])

    assert first_model() == "Fake:fake/widget"
    # The profile is deleted: the widget falls back to the default profile.
    query(dsn, "DELETE FROM model_profiles WHERE name = 'Widget model'")
    assert first_model() == "Fake:fake/chat"
    assert "widget.update" in audit_actions(dsn)
