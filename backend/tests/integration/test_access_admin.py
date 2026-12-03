"""Access rules, the explainer and View as (task 4.4 Check, DESIGN §6.3, §6.5):

- changing a folder rule changes search results within seconds (the real worker running);
- **View as** results equal that user's real search (property test across random users
  and questions);
- the "Why can these people see it?" explanation, the People & roles API, the principals
  cache cleared after every change, and audit rows.

Real Postgres, the real app and worker (fixtures from test_admin_api)."""

# The `env` and `admin` fixtures are imported from test_admin_api and used as arguments.
# ruff: noqa: F811

from __future__ import annotations

import asyncio
import json
import threading
import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import asyncpg
import pytest
from fastapi.testclient import TestClient
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from lumen.access.principals import principals_for
from lumen.ids import uuid7
from lumen.jobs.worker import run_worker
from lumen.search.query import search

from .test_admin_api import (  # noqa: F401 (fixtures)
    FAST,
    admin,
    audit_actions,
    env,
    query,
    sign_in,
    upload,
    upload_source,
    work,
)
from .test_search import add_document

# --- helpers ---------------------------------------------------------------------------


@contextmanager
def running_worker(env: dict[str, Any]) -> Iterator[None]:
    """The real worker running in the background (as in production) until the block ends."""
    ready = threading.Event()
    state: dict[str, Any] = {}

    def main() -> None:
        async def go() -> None:
            state["loop"] = asyncio.get_running_loop()
            state["stop"] = asyncio.Event()
            ready.set()
            await run_worker(
                env["settings"], state["stop"], options=FAST, dsn=env["dsn"], worker_id="live"
            )

        asyncio.run(go())

    thread = threading.Thread(target=main, daemon=True)
    thread.start()
    assert ready.wait(10)
    try:
        yield
    finally:
        state["loop"].call_soon_threadsafe(state["stop"].set)
        thread.join(30)


def found(env: dict[str, Any], principals: list[str], question: str) -> list[str]:
    """External ids of the documents a person with these principals finds (real search)."""
    results = asyncio.run(search(env["settings"], question, principals))
    return [item.ranked.hit.external_id for item in results]


def wait_until(condition: Any, seconds: float) -> float:
    """Poll `condition` until true; the seconds it took (fails after `seconds`)."""
    started = time.monotonic()
    while not condition():
        assert time.monotonic() - started < seconds, f"not within {seconds} s"
        time.sleep(0.1)
    return time.monotonic() - started


def add_user(dsn: str, email: str, status: str = "active") -> uuid.UUID:
    user_id = uuid7()
    query(
        dsn,
        "INSERT INTO users (id, email, display_name, status) VALUES ($1, $2, $3, $4)",
        user_id,
        email,
        email.split("@")[0].title(),
        status,
    )
    return user_id


def add_group(dsn: str, kind: str, key: str, managed_by: str = "portal") -> uuid.UUID:
    group_id = uuid7()
    query(
        dsn,
        "INSERT INTO groups (id, kind, key, display_name, managed_by) VALUES ($1, $2, $3, $3, $4)",
        group_id,
        kind,
        key,
        managed_by,
    )
    return group_id


def add_member(dsn: str, group_id: uuid.UUID, user_id: uuid.UUID) -> None:
    query(dsn, "INSERT INTO group_members (group_id, user_id) VALUES ($1, $2)", group_id, user_id)


def cached_principals(dsn: str, user_id: uuid.UUID) -> frozenset[str]:
    """What the app's request dependency (`current_context`) uses: the 60 s cache."""

    async def go() -> frozenset[str]:
        conn = await asyncpg.connect(dsn)
        try:
            return await principals_for(conn, user_id)
        finally:
            await conn.close()

    return asyncio.run(go())


# --- Re-applying access when a rule changes --------------------------------------------


def test_check_changing_a_folder_rule_changes_search_results_within_seconds(
    admin: TestClient, env: dict[str, Any]
) -> None:
    source = upload_source(admin)
    upload(
        admin,
        source["id"],
        {
            "Finance/budget.md": b"# Budget\n\nThe travel budget for next year.\n",
            "notes.md": b"# Notes\n\nTravel notes from the team.\n",
        },
    )
    work(env)
    question = "travel budget"
    assert "Finance/budget.md" in found(env, ["everyone"], question)

    rules = f"/api/admin/sources/{source['id']}/access-rules"
    with running_worker(env):
        rule = admin.post(rules, json={"path_prefix": "/Finance/", "access": ["role:finance"]})
        assert rule.status_code == 201, rule.text
        hidden = wait_until(
            lambda: "Finance/budget.md" not in found(env, ["everyone"], question), 10
        )
        assert "Finance/budget.md" in found(env, ["everyone", "role:finance"], question)
        assert "notes.md" in found(env, ["everyone"], question)

        assert admin.delete(f"{rules}/{rule.json()['id']}").status_code == 204
        shown = wait_until(lambda: "Finance/budget.md" in found(env, ["everyone"], question), 10)
    print(f"rule added -> hidden in {hidden:.2f} s; rule removed -> visible in {shown:.2f} s")


# --- View as ---------------------------------------------------------------------------

TOPICS = ["travel", "budget", "holiday", "laptop", "hiring", "parking"]


@pytest.fixture
def corpus(env: dict[str, Any]) -> dict[str, Any]:
    """Roles, groups, a source group, a role grant, and documents restricted to each."""
    dsn = env["dsn"]
    source_id = uuid7()
    query(
        dsn,
        "INSERT INTO connectors (id, type, name, config) VALUES ($1, 'upload', 'Wiki', '{}')",
        source_id,
    )
    groups = {
        "role:finance": add_group(dsn, "role", "finance"),
        "role:hr": add_group(dsn, "role", "hr"),
        "group:eng": add_group(dsn, "group", "eng", "idp"),
        "group:sales": add_group(dsn, "group", "sales", "idp"),
        f"src:{source_id}:team": add_group(dsn, "source", f"{source_id}:team", "connector"),
    }
    # Everyone in group eng has role hr.
    query(
        dsn,
        "INSERT INTO role_grants (role_id, group_id) VALUES ($1, $2)",
        groups["role:hr"],
        groups["group:eng"],
    )
    access_lists: list[list[str]] = [
        ["everyone"],
        ["public"],
        [],
        ["role:finance"],
        ["role:hr"],
        ["group:eng"],
        ["group:sales"],
        [f"src:{source_id}:team"],
        ["role:finance", "group:sales"],
        ["user:00000000-0000-7000-8000-000000000001"],
    ]

    async def fill() -> None:
        conn = await asyncpg.connect(dsn)
        try:
            for n, access in enumerate(access_lists):
                for topic in TOPICS[n % 3 :: 2]:
                    await add_document(
                        conn,
                        f"{topic}-{n}",
                        [f"The {topic} policy, part {n}.", f"More about {topic} rules."],
                        access,
                    )
        finally:
            await conn.close()

    asyncio.run(fill())
    return {"source_id": source_id, "groups": groups}


@settings(
    max_examples=25,
    deadline=None,
    suppress_health_check=[HealthCheck.function_scoped_fixture],
)
@given(
    status=st.sampled_from(["active", "active", "active", "suspended", "deleted"]),
    memberships=st.sets(
        st.sampled_from(["role:finance", "role:hr", "group:eng", "group:sales", "source"])
    ),
    own_document=st.booleans(),
    question=st.sampled_from(TOPICS).map(lambda topic: f"{topic} policy"),
)
def test_check_view_as_equals_the_users_real_search(
    admin: TestClient,
    env: dict[str, Any],
    corpus: dict[str, Any],
    status: str,
    memberships: set[str],
    own_document: bool,
    question: str,
) -> None:
    dsn = env["dsn"]
    user_id = add_user(dsn, f"{uuid.uuid4().hex[:12]}@example.com", status)
    groups = corpus["groups"]
    source_group = f"src:{corpus['source_id']}:team"
    for name in memberships:
        add_member(dsn, groups[source_group if name == "source" else name], user_id)
    if own_document:

        async def mine() -> None:
            conn = await asyncpg.connect(dsn)
            try:
                await add_document(
                    conn, f"mine-{user_id}", [f"My {question} notes."], [f"user:{user_id}"]
                )
            finally:
                await conn.close()

        asyncio.run(mine())

    # The principals worked out by hand from DESIGN §6.2.
    expected: set[str] = set()
    if status == "active":
        expected = {"everyone", "public", f"user:{user_id}"}
        expected |= {source_group if name == "source" else name for name in memberships}
        if "group:eng" in memberships:
            expected.add("role:hr")  # through the role grant
    real = cached_principals(dsn, user_id)
    assert real == expected

    response = admin.post(
        "/api/admin/access/view-as", json={"user_id": str(user_id), "question": question}
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["user"]["id"] == str(user_id)
    assert body["principals"] == sorted(real)

    # The user's real search: their principals from the request dependency's cache.
    real_results = asyncio.run(search(env["settings"], question, sorted(real)))
    assert [r["chunk_id"] for r in body["results"]] == [
        str(item.ranked.hit.chunk_id) for item in real_results
    ]
    for result in body["results"]:
        assert result["granted_by"] == sorted(set(result["access"]) & real)
        assert result["granted_by"]  # nothing is shown without a reason
    if status != "active":
        assert body["results"] == []
    if own_document and status == "active":
        assert any(r["title"] == f"mine-{user_id}" for r in body["results"])


def test_view_as_is_audited_without_the_question(
    admin: TestClient, env: dict[str, Any], corpus: dict[str, Any]
) -> None:
    user_id = add_user(env["dsn"], "priya@example.com")
    question = "travel policy for Priya"
    response = admin.post(
        "/api/admin/access/view-as", json={"user_id": str(user_id), "question": question}
    )
    assert response.status_code == 200
    (row,) = query(
        env["dsn"],
        "SELECT actor_id, target, details FROM audit_log WHERE action = 'access.view_as'",
    )
    assert row["actor_id"] == env["users"]["admin@example.com"]
    assert row["target"] == f"user:{user_id}"
    details = json.loads(row["details"])
    assert set(details) == {"query_hash", "results"}
    assert details["results"] == len(response.json()["results"])
    assert "Priya" not in row["details"] and "travel" not in row["details"]

    missing = admin.post(
        "/api/admin/access/view-as", json={"user_id": str(uuid.uuid4()), "question": "x"}
    )
    assert missing.status_code == 404
    blank = admin.post(
        "/api/admin/access/view-as", json={"user_id": str(user_id), "question": "   "}
    )
    assert blank.status_code == 422


# --- Why can these people see it? -------------------------------------------------------


def test_the_access_explanation(admin: TestClient, env: dict[str, Any]) -> None:
    dsn = env["dsn"]
    finance = add_group(dsn, "role", "finance")
    accounts = add_group(dsn, "group", "accounts", "idp")
    query(dsn, "INSERT INTO role_grants (role_id, group_id) VALUES ($1, $2)", finance, accounts)
    direct = add_user(dsn, "direct@example.com")
    through = add_user(dsn, "through@example.com")
    gone = add_user(dsn, "gone@example.com", "suspended")
    add_member(dsn, finance, direct)
    add_member(dsn, accounts, through)
    add_member(dsn, accounts, gone)

    source = upload_source(admin)
    upload(admin, source["id"], {"Finance/budget.md": b"# Budget\n\nNumbers.\n"})
    work(env)
    rules = f"/api/admin/sources/{source['id']}/access-rules"
    rule = admin.post(rules, json={"path_prefix": "/Finance/", "access": ["role:finance"]})
    work(env)
    items = admin.get("/api/admin/documents", params={"q": "budget"}).json()["items"]
    doc_id = items[0]["id"]

    why = admin.get(f"/api/admin/documents/{doc_id}/access").json()
    assert why["access"] == ["role:finance"] and why["decided_by"] == "rule"
    assert why["update_pending"] is False and why["warning"] is None
    steps = {step["name"]: step for step in why["steps"]}
    assert steps["rule"]["used"] and steps["rule"]["rule_prefix"] == "/Finance/"
    assert not steps["override"]["applies"] and not steps["default"]["used"]
    (role,) = why["principals"]
    assert role["principal"] == "role:finance" and role["kind"] == "role"
    assert role["known"] is True and role["people"] == 2  # direct + through; not suspended
    assert role["through"] == ["accounts"]

    # A rule change not yet applied by the worker shows as pending.
    admin.put(
        f"{rules}/{rule.json()['id']}", json={"path_prefix": "/Finance/", "access": ["role:cfo"]}
    )
    pending = admin.get(f"/api/admin/documents/{doc_id}/access").json()
    assert pending["update_pending"] is True and pending["access"] == ["role:finance"]
    work(env)
    after = admin.get(f"/api/admin/documents/{doc_id}/access").json()
    assert after["update_pending"] is False
    (cfo,) = after["principals"]
    assert cfo["known"] is False and cfo["people"] == 0  # no such role yet

    # An override wins; nobody gets a warning.
    admin.put(f"/api/admin/documents/{doc_id}/access-override", json={"access": []})
    nobody = admin.get(f"/api/admin/documents/{doc_id}/access").json()
    assert nobody["decided_by"] == "override" and nobody["access"] == []
    assert nobody["warning"] and nobody["principals"] == []
    person = f"user:{direct}"
    admin.put(
        f"/api/admin/documents/{doc_id}/access-override", json={"access": ["everyone", person]}
    )
    both = {
        p["principal"]: p
        for p in admin.get(f"/api/admin/documents/{doc_id}/access").json()["principals"]
    }
    assert both["everyone"]["people"] == 4  # active: admin, user, direct, through
    assert both[person]["name"] == "Direct" and both[person]["people"] == 1
    assert admin.get(f"/api/admin/documents/{uuid.uuid4()}/access").status_code == 404


# --- People & roles ----------------------------------------------------------------------


def test_roles_create_rename_members_grants_delete(admin: TestClient, env: dict[str, Any]) -> None:
    dsn = env["dsn"]
    person = add_user(dsn, "asha@example.com")
    colleague = add_user(dsn, "ravi@example.com")
    eng = add_group(dsn, "group", "eng", "idp")
    add_member(dsn, eng, colleague)

    created = admin.post("/api/admin/roles", json={"key": "finance", "display_name": "Finance"})
    assert created.status_code == 201, created.text
    role = created.json()
    assert role["key"] == "finance" and role["members"] == 0 and role["granted_to"] == []
    duplicate = admin.post("/api/admin/roles", json={"key": "finance", "display_name": "Again"})
    assert duplicate.status_code == 409
    bad = admin.post("/api/admin/roles", json={"key": "has space", "display_name": "Bad"})
    assert bad.status_code == 400 and bad.json()["code"] == "invalid_principal"

    renamed = admin.patch(f"/api/admin/roles/{role['id']}", json={"display_name": "Finance team"})
    assert renamed.status_code == 200 and renamed.json()["display_name"] == "Finance team"
    assert renamed.json()["key"] == "finance"  # the key never changes

    # Direct membership: the cached principals are cleared at once.
    assert "role:finance" not in cached_principals(dsn, person)
    added = admin.put(f"/api/admin/roles/{role['id']}/members/{person}")
    assert added.status_code == 200
    assert [m["id"] for m in added.json()["member_list"]] == [str(person)]
    assert "role:finance" in cached_principals(dsn, person)
    assert admin.put(f"/api/admin/roles/{role['id']}/members/{uuid.uuid4()}").status_code == 404

    # A role grant: everyone in group eng has the role.
    assert "role:finance" not in cached_principals(dsn, colleague)
    granted = admin.put(f"/api/admin/roles/{role['id']}/grants/{eng}")
    assert granted.status_code == 200
    assert [g["key"] for g in granted.json()["granted_to"]] == ["eng"]
    assert granted.json()["people"] == 2
    assert "role:finance" in cached_principals(dsn, colleague)
    other_role = admin.post("/api/admin/roles", json={"key": "hr", "display_name": "HR"}).json()
    refused = admin.put(f"/api/admin/roles/{role['id']}/grants/{other_role['id']}")
    assert refused.status_code == 400  # roles are granted to groups, not to roles

    listing = {r["key"]: r for r in admin.get("/api/admin/roles").json()}
    assert listing["finance"]["members"] == 1 and listing["finance"]["people"] == 2

    assert admin.delete(f"/api/admin/roles/{role['id']}/grants/{eng}").status_code == 204
    assert "role:finance" not in cached_principals(dsn, colleague)
    assert admin.delete(f"/api/admin/roles/{role['id']}/members/{person}").status_code == 204
    assert "role:finance" not in cached_principals(dsn, person)

    admin.put(f"/api/admin/roles/{role['id']}/members/{person}")
    assert admin.delete(f"/api/admin/roles/{role['id']}").status_code == 204
    assert admin.get(f"/api/admin/roles/{role['id']}").status_code == 404
    assert "role:finance" not in cached_principals(dsn, person)
    assert (
        query(dsn, "SELECT 1 FROM group_members WHERE group_id = $1", uuid.UUID(role["id"])) == []
    )

    actions = audit_actions(dsn)
    for action in ("role.create", "role.update", "role.member", "role.grant", "role.delete"):
        assert action in actions, action
    (row,) = query(dsn, "SELECT details FROM audit_log WHERE action = 'role.delete'")
    assert json.loads(row["details"]) == {"key": "finance", "members": 1, "grants": 0}


def test_people_and_groups(admin: TestClient, env: dict[str, Any]) -> None:
    dsn = env["dsn"]
    asha = add_user(dsn, "asha@example.com")
    add_user(dsn, "old@example.com", "suspended")
    eng = add_group(dsn, "group", "eng", "idp")
    hr = add_group(dsn, "role", "hr")
    finance = add_group(dsn, "role", "finance")
    add_member(dsn, eng, asha)
    add_member(dsn, finance, asha)
    query(dsn, "INSERT INTO role_grants (role_id, group_id) VALUES ($1, $2)", hr, eng)

    people = admin.get("/api/admin/people").json()
    assert people["total"] == 4  # admin, user, asha, old
    found_asha = admin.get("/api/admin/people", params={"q": "asha"}).json()["items"]
    assert [p["email"] for p in found_asha] == ["asha@example.com"]
    assert found_asha[0]["roles"] == ["finance"] and found_asha[0]["groups"] == ["eng"]
    suspended = admin.get("/api/admin/people", params={"q": "old"}).json()["items"]
    assert suspended[0]["status"] == "suspended"

    detail = admin.get(f"/api/admin/people/{asha}").json()
    assert {(m["kind"], m["key"]) for m in detail["memberships"]} == {
        ("group", "eng"),
        ("role", "finance"),
    }
    assert detail["roles_through_groups"] == [
        {"role_key": "hr", "role_name": "hr", "group_key": "eng", "group_name": "eng"}
    ]
    assert detail["principals"] == sorted(
        {"everyone", "public", f"user:{asha}", "group:eng", "role:finance", "role:hr"}
    )
    assert admin.get(f"/api/admin/people/{uuid.uuid4()}").status_code == 404

    groups = admin.get("/api/admin/people/groups").json()
    (eng_out,) = [g for g in groups if g["key"] == "eng"]
    assert eng_out["kind"] == "group" and eng_out["members"] == 1 and eng_out["roles"] == ["hr"]
    assert all(g["kind"] in ("group", "source") for g in groups)  # roles have their own page
    assert admin.get("/api/admin/people/groups", params={"kind": "source"}).json() == []
    eng_detail = admin.get(f"/api/admin/people/groups/{eng}").json()
    assert [m["email"] for m in eng_detail["member_list"]] == ["asha@example.com"]
    assert admin.get(f"/api/admin/people/groups/{hr}").status_code == 404  # a role


def test_people_and_roles_need_an_admin(env: dict[str, Any]) -> None:
    client = sign_in(env["client"], "user@example.com")
    for method, path in (
        ("GET", "/api/admin/people"),
        ("GET", "/api/admin/roles"),
        ("POST", "/api/admin/roles"),
        ("POST", "/api/admin/access/view-as"),
    ):
        assert client.request(method, path).status_code == 403, path
