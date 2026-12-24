"""Admin by portal designation (pilot, 2026-12-24): a widget's `admin_designations` turn a
host token's `designation` into Lumen admin at sign-in, and take designation-given admin
away again. Admins made by hand never change. Pilot exception to AGENTS §2 rule 11,
approved by the developer.

The `env` fixture is imported from test_admin_api and used as an argument.
"""

# ruff: noqa: F811

from __future__ import annotations

from typing import Any

import pytest
from fastapi.testclient import TestClient

from lumen.access.principals import forget

from .test_admin_api import env, query, sign_in  # noqa: F401 (fixture)
from .test_widget_session import (
    as_widget,
    host_token,
    make_widget,
    principals_of_email,
    signed_out,
    start,
)

USER = "user@example.com"
ADMIN = "admin@example.com"


def set_designations(client: TestClient, widget: dict[str, Any], values: list[str]) -> Any:
    admin = sign_in(client, ADMIN)
    response = admin.patch(
        f"/api/admin/widgets/{widget['id']}", json={"admin_designations": values}
    )
    signed_out(client)
    return response


def admin_flags(dsn: str, email: str) -> tuple[bool, bool]:
    row = query(dsn, "SELECT is_admin, admin_by_designation FROM users WHERE email = $1", email)
    return row[0]["is_admin"], row[0]["admin_by_designation"]


def sign_in_as(client: TestClient, widget: dict[str, Any], email: str, **claims: Any) -> str:
    response = start(client, widget, host_token(widget, sub=email, **claims))
    assert response.status_code == 201, response.text
    return str(response.json()["token"])


@pytest.fixture
def widget(env: dict[str, Any]) -> dict[str, Any]:
    forget()
    made = make_widget(sign_in(env["client"], ADMIN))
    signed_out(env["client"])
    return made


def test_without_a_list_a_designation_grants_nothing(
    env: dict[str, Any], widget: dict[str, Any]
) -> None:
    sign_in_as(env["client"], widget, USER, designation="Director")
    assert admin_flags(env["dsn"], USER) == (False, False)


def test_a_listed_designation_makes_an_admin_and_another_takes_it_away(
    env: dict[str, Any], widget: dict[str, Any]
) -> None:
    client, dsn = env["client"], env["dsn"]
    assert set_designations(client, widget, ["Director", "HR"]).status_code == 200
    before = principals_of_email(dsn, USER)

    session = sign_in_as(client, widget, USER, designation="  director ")  # case, spaces
    assert admin_flags(dsn, USER) == (True, True)
    assert client.get("/api/me", headers=as_widget(session)).json()["user"]["is_admin"] is True
    # Reading access is unchanged, and the admin portal still needs a Lumen sign-in.
    assert principals_of_email(dsn, USER) == before
    assert client.get("/api/admin/widgets", headers=as_widget(session)).status_code == 403

    # No designation in the token: nothing changes.
    sign_in_as(client, widget, USER)
    assert admin_flags(dsn, USER) == (True, True)

    sign_in_as(client, widget, USER, designation="Employee")
    assert admin_flags(dsn, USER) == (False, False)

    actions = [r["action"] for r in query(dsn, "SELECT action FROM audit_log ORDER BY id")]
    assert "user.admin_by_designation" in actions
    assert "user.admin_removed_by_designation" in actions
    details = query(
        dsn, "SELECT details::text AS d FROM audit_log WHERE action LIKE 'user.admin_%'"
    )
    assert all("irector" not in r["d"] and "mployee" not in r["d"] for r in details)


def test_the_match_is_exact(env: dict[str, Any], widget: dict[str, Any]) -> None:
    set_designations(env["client"], widget, ["Manager"])
    sign_in_as(env["client"], widget, USER, designation="Assistant Manager")
    assert admin_flags(env["dsn"], USER) == (False, False)


def test_admins_made_by_hand_never_change(env: dict[str, Any], widget: dict[str, Any]) -> None:
    set_designations(env["client"], widget, ["Director"])
    sign_in_as(env["client"], widget, ADMIN, designation="Trainee")
    assert admin_flags(env["dsn"], ADMIN) == (True, False)


def test_an_empty_list_turns_it_off(env: dict[str, Any], widget: dict[str, Any]) -> None:
    client, dsn = env["client"], env["dsn"]
    set_designations(client, widget, ["Director"])
    sign_in_as(client, widget, USER, designation="Director")
    set_designations(client, widget, [])
    sign_in_as(client, widget, USER, designation="Employee")
    assert admin_flags(dsn, USER) == (True, True)  # off: sign-in changes nothing


def test_odd_designation_claims_are_ignored(env: dict[str, Any], widget: dict[str, Any]) -> None:
    set_designations(env["client"], widget, ["Director"])
    for odd in (["Director"], 7, "", "D" * 101):
        sign_in_as(env["client"], widget, USER, designation=odd)
        assert admin_flags(env["dsn"], USER) == (False, False), odd


def test_the_list_is_tidied_and_returned(env: dict[str, Any], widget: dict[str, Any]) -> None:
    response = set_designations(
        env["client"], widget, [" Director ", "director", "", "Reporting  Manager"]
    )
    assert response.status_code == 200, response.text
    assert response.json()["admin_designations"] == ["Director", "Reporting Manager"]
    admin = sign_in(env["client"], ADMIN)
    assert admin.get(f"/api/admin/widgets/{widget['id']}").json()["admin_designations"] == [
        "Director",
        "Reporting Manager",
    ]
    assert set_designations(env["client"], widget, ["x" * 101]).status_code == 422
