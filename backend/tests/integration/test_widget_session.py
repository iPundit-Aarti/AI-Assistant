"""Widget sign-in (task 7.2 Check, DESIGN §16.2, §19.1). Security critical.

The host app's server signs a short-lived token (HS256, the widget's signing secret); the
widget sends it to `POST /api/widget/session` and gets a widget session, used as
`Authorization: Bearer …` (decided by the developer, 2026-12-05). Expired, reused,
wrong-origin, wrong-signature and suspended-user tokens are refused; roles and groups
never come from the token; anonymous visitors (hidden visitor accounts, decided
2026-12-05) see only `public` documents. Real Postgres and the real app.
"""

# The `env` fixture is imported from test_admin_api and used as an argument.
# ruff: noqa: F811

from __future__ import annotations

import asyncio
import json
import time
import uuid
from typing import Any

import asyncpg
import jwt
import pytest
from fastapi.testclient import TestClient

from lumen.access.principals import forget, principals_for
from lumen.llm import fake

from .test_admin_api import env, query, sign_in  # noqa: F401 (fixture)
from .test_conversations_api import add_document_sync, add_model, events

SITE = "https://intranet.example.com"
OTHER_SITE = "https://evil.example.com"
PUBLIC_TEXT = "Opening hours are 9 to 5 on weekdays."
EVERYONE_TEXT = "Employees get 20 days of annual leave."


# --- Helpers ---------------------------------------------------------------------------------


def make_widget(admin: TestClient, **fields: Any) -> dict[str, Any]:
    body = {"name": "Intranet", "allowed_origins": [SITE], **fields}
    response = admin.post("/api/admin/widgets", json=body)
    assert response.status_code == 201, response.text
    return dict(response.json())


def signed_out(client: TestClient) -> TestClient:
    """The same app, as a browser on the host site: no Lumen cookie, no CSRF header."""
    client.cookies.clear()
    client.headers.pop("X-CSRF-Token", None)
    return client


def host_token(widget: dict[str, Any], secret: str | None = None, **claims: Any) -> str:
    """What the host app's server signs (§16.2)."""
    payload = {
        "iss": widget["id"],
        "sub": "user@example.com",
        "name": "Priya S",
        "exp": int(time.time()) + 300,
        "jti": uuid.uuid4().hex,
        **claims,
    }
    payload = {key: value for key, value in payload.items() if value is not None}
    return jwt.encode(payload, secret or widget["signing_secret"], algorithm="HS256")


def start(
    client: TestClient,
    widget: dict[str, Any],
    token: str | None,
    origin: str | None = SITE,
    bearer: str | None = None,
) -> Any:
    headers = {"Origin": origin} if origin else {}
    if bearer:
        headers["Authorization"] = f"Bearer {bearer}"
    body: dict[str, Any] = {"widget_id": widget["id"]}
    if token is not None:
        body["token"] = token
    return client.post("/api/widget/session", json=body, headers=headers)


def as_widget(token: str, origin: str = SITE) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}", "Origin": origin}


def principals_of_email(dsn: str, email: str) -> frozenset[str]:
    async def go() -> frozenset[str]:
        conn = await asyncpg.connect(dsn)
        try:
            user_id = await conn.fetchval("SELECT id FROM users WHERE email = $1", email)
            forget(user_id)
            return await principals_for(conn, user_id)
        finally:
            await conn.close()

    return asyncio.run(go())


def refusal(response: Any) -> str:
    body = response.json()
    return str(body["details"].get("reason", ""))


@pytest.fixture
def widget(env: dict[str, Any]) -> dict[str, Any]:
    forget()
    made = make_widget(sign_in(env["client"], "admin@example.com"))
    signed_out(env["client"])
    return made


@pytest.mark.parametrize("widget_id", ["example", str(uuid.uuid4())])
def test_an_unknown_or_mistyped_widget_id_is_refused_plainly(
    env: dict[str, Any], widget: dict[str, Any], widget_id: str
) -> None:
    # A host page with a wrong ID gets "this widget doesn't exist", not a 422 the widget
    # would show as "can't reach Lumen".
    response = start(env["client"], {**widget, "id": widget_id}, None)
    assert response.status_code == 401, response.text
    assert refusal(response) == "widget"


# --- Check: a good token gives a widget session ------------------------------------------------


def test_a_signed_host_token_starts_a_widget_session(
    env: dict[str, Any], widget: dict[str, Any]
) -> None:
    client = env["client"]
    response = start(client, widget, host_token(widget))
    assert response.status_code == 201, response.text
    session = response.json()
    assert session["anonymous"] is False
    assert session["display_name"]
    assert 29 * 60 <= session["expires_in"] <= 30 * 60  # 30 minutes (§16.2)
    assert "lumen_session" not in response.cookies  # a header token, never a cookie

    # The session token works as a bearer token, without a CSRF header (no cookie).
    me = client.get("/api/me", headers=as_widget(session["token"]))
    assert me.status_code == 200, me.text
    assert me.json()["user"]["email"] == "user@example.com"
    created = client.post("/api/conversations", json={}, headers=as_widget(session["token"]))
    assert created.status_code == 201, created.text
    assert created.json()["channel"] == "widget"
    row = query(
        env["dsn"], "SELECT widget_id FROM conversations WHERE id = $1",
        uuid.UUID(created.json()["id"]),
    )  # fmt: skip
    assert str(row[0]["widget_id"]) == widget["id"]

    # Stored only as a hash, kind widget, with its widget and site.
    stored = query(env["dsn"], "SELECT id, kind, data FROM sessions WHERE kind = 'widget'")
    assert len(stored) == 1
    assert stored[0]["id"] != session["token"]
    data = json.loads(stored[0]["data"])
    assert data["widget_id"] == widget["id"]
    assert data["origin"] == SITE
    actions = [r["action"] for r in query(env["dsn"], "SELECT action FROM audit_log")]
    assert "widget.session" in actions


def test_check_expired_tokens_are_refused(env: dict[str, Any], widget: dict[str, Any]) -> None:
    response = start(env["client"], widget, host_token(widget, exp=int(time.time()) - 60))
    assert response.status_code == 401
    assert refusal(response) == "expired"


def test_tokens_must_be_short_lived(env: dict[str, Any], widget: dict[str, Any]) -> None:
    """5-minute tokens (§19.1): a token valid for an hour, or without an expiry, is refused."""
    long_lived = host_token(widget, exp=int(time.time()) + 3600)
    assert refusal(start(env["client"], widget, long_lived)) == "invalid"
    assert refusal(start(env["client"], widget, host_token(widget, exp=None))) == "invalid"


def test_check_reused_tokens_are_refused(env: dict[str, Any], widget: dict[str, Any]) -> None:
    token = host_token(widget)
    assert start(env["client"], widget, token).status_code == 201
    again = start(env["client"], widget, token)
    assert again.status_code == 401
    assert refusal(again) == "reused"
    # Another token with the same jti is refused too.
    first = host_token(widget, jti="same-id")
    assert start(env["client"], widget, first).status_code == 201
    assert refusal(start(env["client"], widget, host_token(widget, jti="same-id"))) == "reused"


def test_check_wrong_origin_is_refused(env: dict[str, Any], widget: dict[str, Any]) -> None:
    for origin in (OTHER_SITE, None, "https://intranet.example.com.evil.com", "null"):
        response = start(env["client"], widget, host_token(widget), origin=origin)
        assert response.status_code == 403, origin
        assert refusal(response) == "origin"


def test_check_wrong_signature_is_refused(env: dict[str, Any], widget: dict[str, Any]) -> None:
    client = env["client"]
    forged = host_token(widget, secret="not-the-widget-secret-at-all-0123456789")  # noqa: S106
    assert refusal(start(client, widget, forged)) == "invalid"
    # No signature ("alg": "none") and another algorithm are refused.
    unsigned = jwt.encode(
        {"iss": widget["id"], "sub": "user@example.com", "exp": int(time.time()) + 60,
         "jti": "x"}, key=None, algorithm="none",
    )  # fmt: skip
    assert refusal(start(client, widget, unsigned)) == "invalid"
    hs512 = jwt.encode(
        {"iss": widget["id"], "sub": "user@example.com", "exp": int(time.time()) + 60,
         "jti": "y"}, widget["signing_secret"], algorithm="HS512",
    )  # fmt: skip
    assert refusal(start(client, widget, hs512)) == "invalid"
    # Signed for another widget, or garbage.
    assert refusal(start(client, widget, host_token(widget, iss=str(uuid.uuid4())))) == "invalid"
    assert refusal(start(client, widget, "not.a.token")) == "invalid"


def test_check_suspended_users_are_refused(env: dict[str, Any], widget: dict[str, Any]) -> None:
    query(env["dsn"], "UPDATE users SET status = 'suspended' WHERE email = 'user@example.com'")
    response = start(env["client"], widget, host_token(widget))
    assert response.status_code == 401
    assert refusal(response) == "user"


def test_a_suspended_user_loses_their_widget_session(
    env: dict[str, Any], widget: dict[str, Any]
) -> None:
    client = env["client"]
    token = start(client, widget, host_token(widget)).json()["token"]
    query(env["dsn"], "UPDATE users SET status = 'suspended' WHERE email = 'user@example.com'")
    assert client.get("/api/me", headers=as_widget(token)).status_code == 401


def test_unknown_people_are_refused_unless_the_widget_creates_them(
    env: dict[str, Any], widget: dict[str, Any]
) -> None:
    client = env["client"]
    stranger = host_token(widget, sub="new.person@example.com")
    assert refusal(start(client, widget, stranger)) == "user"

    admin = sign_in(client, "admin@example.com")
    changed = admin.patch(f"/api/admin/widgets/{widget['id']}", json={"auto_create_users": True})
    assert changed.status_code == 200, changed.text
    signed_out(client)
    response = start(client, widget, host_token(widget, sub="New.Person@example.com"))
    assert response.status_code == 201, response.text
    row = query(
        env["dsn"],
        "SELECT display_name, is_admin, kind, password_hash FROM users "
        "WHERE email = 'new.person@example.com'",
    )
    assert row[0]["display_name"] == "Priya S"
    assert row[0]["is_admin"] is False
    assert row[0]["kind"] == "person"
    assert row[0]["password_hash"] is None
    # Created without any roles or groups (§16.2).
    new_id = query(env["dsn"], "SELECT id FROM users WHERE email = 'new.person@example.com'")
    assert principals_of_email(env["dsn"], "new.person@example.com") == {
        "everyone",
        "public",
        f"user:{new_id[0]['id']}",
    }


# --- Check: roles and groups never come from the token -----------------------------------------


def test_check_groups_in_the_token_grant_nothing(
    env: dict[str, Any], widget: dict[str, Any]
) -> None:
    client = env["client"]
    before = principals_of_email(env["dsn"], "user@example.com")
    token = host_token(
        widget,
        groups=["admin"],
        roles=["admin", "finance"],
        is_admin=True,
        principals=["role:finance"],
    )
    session = start(client, widget, token).json()["token"]
    assert principals_of_email(env["dsn"], "user@example.com") == before
    me = client.get("/api/me", headers=as_widget(session)).json()
    assert me["user"]["is_admin"] is False
    assert client.get("/api/admin/widgets", headers=as_widget(session)).status_code == 403


def test_an_admins_widget_session_never_reaches_the_portal(
    env: dict[str, Any], widget: dict[str, Any]
) -> None:
    """The widget runs on another site; even an administrator's widget session can only
    chat (the portal needs the Lumen sign-in itself)."""
    client = env["client"]
    session = start(client, widget, host_token(widget, sub="admin@example.com")).json()["token"]
    for path in ("/api/admin/widgets", "/api/admin/sources", "/api/admin/audit"):
        assert client.get(path, headers=as_widget(session)).status_code == 403, path


def test_widget_sessions_and_web_sessions_are_not_interchangeable(
    env: dict[str, Any], widget: dict[str, Any]
) -> None:
    client = env["client"]
    session = start(client, widget, host_token(widget)).json()["token"]
    # A widget session token in the cookie is not a web session.
    client.cookies.set("lumen_session", session)
    assert client.get("/api/me").status_code == 401
    client.cookies.clear()
    # A web session's cookie value as a bearer token is not a widget session.
    sign_in(client, "user@example.com")
    web = client.cookies.get("lumen_session")
    assert web
    signed_out(client)
    assert client.get("/api/me", headers=as_widget(web)).status_code == 401


def test_a_widget_session_only_works_from_its_site(
    env: dict[str, Any], widget: dict[str, Any]
) -> None:
    client = env["client"]
    session = start(client, widget, host_token(widget)).json()["token"]
    assert client.get("/api/me", headers=as_widget(session, OTHER_SITE)).status_code == 401
    # Server-side calls send no Origin; the token alone is enough there.
    assert client.get("/api/me", headers={"Authorization": f"Bearer {session}"}).status_code == 200


# --- Check: anonymous visitors see only public documents ---------------------------------------


def test_anonymous_sessions_need_the_widget_setting(
    env: dict[str, Any], widget: dict[str, Any]
) -> None:
    response = start(env["client"], widget, None)
    assert response.status_code == 401
    assert refusal(response) == "anonymous_off"


def test_check_anonymous_visitors_see_only_public_documents(
    env: dict[str, Any], widget: dict[str, Any]
) -> None:
    client = env["client"]
    dsn = env["dsn"]
    add_model(dsn, reply="Here is what I found [1] [2].")
    add_document_sync(dsn, "Opening hours", PUBLIC_TEXT, ["public"])
    add_document_sync(dsn, "Leave policy", EVERYONE_TEXT, ["everyone"])
    admin = sign_in(client, "admin@example.com")
    assert (
        admin.patch(
            f"/api/admin/widgets/{widget['id']}", json={"allow_anonymous": True}
        ).status_code
        == 200
    )
    signed_out(client)

    response = start(client, widget, None)
    assert response.status_code == 201, response.text
    session = response.json()
    assert session["anonymous"] is True
    assert session["display_name"] is None
    visitor = query(
        dsn, "SELECT u.id, u.kind, u.password_hash FROM sessions s JOIN users u "
        "ON u.id = s.user_id WHERE s.kind = 'widget'",
    )[0]  # fmt: skip
    assert visitor["kind"] == "anonymous"
    assert visitor["password_hash"] is None

    async def visitor_principals() -> frozenset[str]:
        conn = await asyncpg.connect(dsn)
        try:
            forget(visitor["id"])
            return await principals_for(conn, visitor["id"])
        finally:
            await conn.close()

    assert asyncio.run(visitor_principals()) == {"public"}

    headers = as_widget(session["token"])
    conversation = client.post("/api/conversations", json={}, headers=headers).json()["id"]
    fake.requests.clear()
    answer = client.post(
        f"/api/conversations/{conversation}/messages",
        json={"text": "When is the office open, and how much leave do I get?"},
        headers=headers,
    )
    assert answer.status_code == 200, answer.text
    streamed = events(answer.text)
    assert streamed[-1][0] == "done"
    cited = [c["title"] for name, data in streamed if name == "citations" for c in data]
    assert cited == ["Opening hours"]
    sent = json.dumps(fake.requests)
    assert "Opening hours are 9 to 5" in sent
    assert EVERYONE_TEXT not in sent and EVERYONE_TEXT not in answer.text

    # Visitors are not people: not in the portal's people list.
    people = admin_people(env)
    assert all(not p["email"].endswith(".invalid") for p in people)


def admin_people(env: dict[str, Any]) -> list[dict[str, Any]]:
    client = env["client"]
    admin = sign_in(client, "admin@example.com")
    listed = admin.get("/api/admin/people")
    signed_out(client)
    assert listed.status_code == 200, listed.text
    body = listed.json()
    return list(body["items"] if isinstance(body, dict) else body)


def test_an_anonymous_visitor_keeps_their_conversations_when_renewing(
    env: dict[str, Any], widget: dict[str, Any]
) -> None:
    client = env["client"]
    admin = sign_in(client, "admin@example.com")
    admin.patch(f"/api/admin/widgets/{widget['id']}", json={"allow_anonymous": True})
    signed_out(client)
    first = start(client, widget, None).json()["token"]
    conversation = client.post("/api/conversations", json={}, headers=as_widget(first))
    assert conversation.status_code == 201
    renewed = start(client, widget, None, bearer=first)
    assert renewed.status_code == 201
    listed = client.get("/api/conversations", headers=as_widget(renewed.json()["token"]))
    assert [c["id"] for c in listed.json()] == [conversation.json()["id"]]
    # Without the earlier session, a new visitor starts empty.
    other = start(client, widget, None).json()["token"]
    assert client.get("/api/conversations", headers=as_widget(other)).json() == []


# --- CORS: only the widget's sites, only the widget's endpoints --------------------------------


def preflight(client: TestClient, path: str, origin: str) -> Any:
    return client.options(
        path,
        headers={
            "Origin": origin,
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "authorization, content-type",
        },
    )


def test_cors_allows_only_the_widgets_sites(env: dict[str, Any], widget: dict[str, Any]) -> None:
    client = env["client"]
    allowed = preflight(client, "/api/widget/session", SITE)
    assert allowed.status_code == 204
    assert allowed.headers["access-control-allow-origin"] == SITE
    assert "authorization" in allowed.headers["access-control-allow-headers"].lower()
    assert "access-control-allow-credentials" not in allowed.headers  # bearer, no cookies
    assert "Origin" in allowed.headers.get("vary", "")

    refused = preflight(client, "/api/widget/session", OTHER_SITE)
    assert "access-control-allow-origin" not in refused.headers
    # The portal's API is never open to other sites, even the widget's.
    portal = preflight(client, "/api/admin/widgets", SITE)
    assert "access-control-allow-origin" not in portal.headers
    login = preflight(client, "/api/auth/login", SITE)
    assert "access-control-allow-origin" not in login.headers

    session = start(client, widget, host_token(widget))
    assert session.headers["access-control-allow-origin"] == SITE


def test_cors_follows_widget_changes(env: dict[str, Any], widget: dict[str, Any]) -> None:
    client = env["client"]
    assert (
        "access-control-allow-origin"
        not in preflight(client, "/api/conversations", OTHER_SITE).headers
    )
    admin = sign_in(client, "admin@example.com")
    admin.patch(f"/api/admin/widgets/{widget['id']}", json={"allowed_origins": [OTHER_SITE]})
    signed_out(client)
    assert (
        preflight(client, "/api/conversations", OTHER_SITE).headers["access-control-allow-origin"]
        == OTHER_SITE
    )
    assert (
        "access-control-allow-origin" not in preflight(client, "/api/conversations", SITE).headers
    )


# --- Pilot fix 2026-12-09: a server-side bridge signs in for every question -------------------


def test_ended_widget_sessions_are_removed_at_the_next_sign_in(
    env: dict[str, Any], widget: dict[str, Any]
) -> None:
    client = env["client"]
    assert start(client, widget, host_token(widget)).status_code == 201
    query(env["dsn"], "UPDATE sessions SET expires_at = now() - interval '1 minute'")
    web_before = query(env["dsn"], "SELECT count(*) AS n FROM sessions WHERE kind = 'web'")
    assert start(client, widget, host_token(widget)).status_code == 201
    assert len(query(env["dsn"], "SELECT id FROM sessions WHERE kind = 'widget'")) == 1
    # Only widget sessions are removed here; web sessions are left alone.
    web_after = query(env["dsn"], "SELECT count(*) AS n FROM sessions WHERE kind = 'web'")
    assert web_after[0]["n"] == web_before[0]["n"]


def test_a_bridge_signing_in_for_every_question_keeps_one_conversation(
    env: dict[str, Any], widget: dict[str, Any]
) -> None:
    """The company portal's PHP: a new token and session for every question, only the
    conversation ID kept, the answer polled (`wait: false`)."""
    from .test_conversations_api import answer_later, poll

    add_model(env["dsn"])
    add_document_sync(env["dsn"], "Leave policy", EVERYONE_TEXT, ["everyone"])
    client = env["client"]

    first = start(client, widget, host_token(widget)).json()["token"]
    created = client.post("/api/conversations", json={}, headers=as_widget(first))
    conversation_id = created.json()["id"]
    answer_later(client, conversation_id, "How much leave do I get?", **as_widget(first))
    assert poll(client, conversation_id, **as_widget(first))["answer_error"] is None

    second = start(client, widget, host_token(widget)).json()["token"]
    answer_later(client, conversation_id, "And for part-time staff?", **as_widget(second))
    detail = poll(client, conversation_id, **as_widget(second))
    assert [m["role"] for m in detail["messages"]] == ["user", "assistant", "user", "assistant"]
