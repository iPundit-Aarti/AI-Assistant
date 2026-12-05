"""Widgets API (task 7.2, DESIGN §5.5, §16.2): admins create widgets with their allowed
sites; the signing secret is shown once (on create and on rotate), stored encrypted and
never returned again. The portal page comes with task 7.3."""

# The `env` fixture is imported from test_admin_api and used as an argument.
# ruff: noqa: F811

from __future__ import annotations

import json
from typing import Any

import pytest
from fastapi.testclient import TestClient

from .test_admin_api import admin, audit_actions, env, query, sign_in  # noqa: F401 (fixtures)
from .test_widget_session import SITE, host_token, signed_out, start


def create(admin: TestClient, **fields: Any) -> Any:
    return admin.post(
        "/api/admin/widgets", json={"name": "Intranet", "allowed_origins": [SITE], **fields}
    )


def test_create_shows_the_secret_once(admin: TestClient, env: dict[str, Any]) -> None:
    response = create(admin)
    assert response.status_code == 201, response.text
    made = response.json()
    secret = made["signing_secret"]
    assert len(secret) >= 32
    assert made["allowed_origins"] == [SITE]
    assert made["allow_anonymous"] is False
    assert made["auto_create_users"] is False

    listed = admin.get("/api/admin/widgets")
    assert listed.status_code == 200
    assert [w["id"] for w in listed.json()] == [made["id"]]
    one = admin.get(f"/api/admin/widgets/{made['id']}").json()
    for body in (listed.text, json.dumps(one)):
        assert secret not in body
        assert "signing_secret" not in body

    stored = query(env["dsn"], "SELECT signing_secret_enc FROM widgets")[0]
    assert secret.encode() not in bytes(stored["signing_secret_enc"])
    assert "widget.create" in audit_actions(env["dsn"])
    details = query(env["dsn"], "SELECT details::text AS d FROM audit_log")
    assert all(secret not in row["d"] for row in details)


@pytest.mark.parametrize(
    "origins",
    [
        [],
        ["intranet.example.com"],  # no scheme
        ["ftp://intranet.example.com"],
        ["https://intranet.example.com/portal"],  # a path
        ["https://user:pw@intranet.example.com"],
        ["*"],
        ["https://*.example.com"],
        ["https://a.example.com"] * 21,
    ],
)
def test_allowed_sites_are_checked(admin: TestClient, origins: list[str]) -> None:
    assert create(admin, allowed_origins=origins).status_code == 422


def test_allowed_sites_are_stored_in_one_form(admin: TestClient) -> None:
    made = create(
        admin, allowed_origins=["HTTPS://Intranet.Example.com/", "http://localhost:3000"]
    ).json()
    assert made["allowed_origins"] == ["https://intranet.example.com", "http://localhost:3000"]


def test_update_and_delete(admin: TestClient, env: dict[str, Any]) -> None:
    made = create(admin).json()
    changed = admin.patch(
        f"/api/admin/widgets/{made['id']}",
        json={"name": "Help centre", "allow_anonymous": True, "auto_create_users": True},
    )
    assert changed.status_code == 200, changed.text
    assert changed.json()["name"] == "Help centre"
    assert changed.json()["allow_anonymous"] is True
    assert changed.json()["auto_create_users"] is True
    assert admin.delete(f"/api/admin/widgets/{made['id']}").status_code == 204
    assert admin.get(f"/api/admin/widgets/{made['id']}").status_code == 404
    assert {"widget.update", "widget.delete"} <= set(audit_actions(env["dsn"]))


def test_rotating_the_secret_refuses_tokens_signed_with_the_old_one(
    admin: TestClient, env: dict[str, Any]
) -> None:
    made = create(admin).json()
    rotated = admin.post(f"/api/admin/widgets/{made['id']}/secret")
    assert rotated.status_code == 200, rotated.text
    new_secret = rotated.json()["signing_secret"]
    assert new_secret != made["signing_secret"]
    assert "widget.secret_rotate" in audit_actions(env["dsn"])

    client = signed_out(env["client"])
    old = start(client, made, host_token(made))
    assert old.status_code == 401
    assert start(client, made, host_token(made, secret=new_secret)).status_code == 201


def test_deleting_a_widget_ends_its_sessions(admin: TestClient, env: dict[str, Any]) -> None:
    made = create(admin).json()
    client = signed_out(env["client"])
    token = start(client, made, host_token(made)).json()["token"]
    sign_in(client, "admin@example.com")
    assert client.delete(f"/api/admin/widgets/{made['id']}").status_code == 204
    signed_out(client)
    headers = {"Authorization": f"Bearer {token}", "Origin": SITE}
    assert client.get("/api/me", headers=headers).status_code == 401


def test_unknown_widget(env: dict[str, Any]) -> None:
    client = signed_out(env["client"])
    response = client.post(
        "/api/widget/session",
        json={"widget_id": "00000000-0000-7000-8000-000000000000", "token": "x"},
        headers={"Origin": SITE},
    )
    assert response.status_code == 401
    assert response.json()["details"]["reason"] == "widget"
