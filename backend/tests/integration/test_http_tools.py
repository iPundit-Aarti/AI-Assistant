"""HTTP tools and the Tools page's API (task 8.3 Check, DESIGN §13, §17.3, §19.1):

- an admin registers the CAD mock (MCP) and one HTTP tool, restricts one to
  `role:engineering`, and tests both with the test panel (`POST /api/admin/tools/{id}/test`);
  the restricted tool is offered only to engineers.

Plus: URL templates (placeholders encoded, other arguments as query or JSON body), headers
and secrets, private addresses blocked unless the tool allows them (the shared check of
`lumen.net`), errors and redirects, the health check and bad settings. The HTTP API is
answered by respx; nothing outside this machine is called. `PUBLIC` is a public address
no test sends anything to.
"""

# The `env` and `admin` fixtures are imported and used as arguments.
# ruff: noqa: F811

from __future__ import annotations

import json
import uuid
from collections.abc import Iterator
from typing import Any

import httpx
import pytest
import respx
from fastapi.testclient import TestClient

from lumen.access.principals import forget
from lumen.llm import fake
from lumen.tools import http_tool

from .test_access_admin import add_group, add_member
from .test_admin_api import (  # noqa: F401 (fixtures)
    admin,
    env,
    query,
    sign_in,
)
from .test_mcp_tools import STDIO, add_mcp_tool
from .test_personal_tools import _add_person, answer_text, ask, tool_events, use_model

PUBLIC = "93.184.216.34"
PRICE_URL = f"https://{PUBLIC}/api/parts/{{part}}/price"
ENGINEER = "engineer@example.com"
OTHER = "sales@example.com"
QUESTION = "How much does part P-100 cost? (get_part_price)"
PRICE = '{"part": "P-100", "price": "12.50 EUR"}'


@pytest.fixture(autouse=True)
def clean_state() -> Iterator[None]:
    fake.calls.clear()
    fake.requests.clear()
    fake.offered.clear()
    forget()
    yield
    forget()


@pytest.fixture
def stdio_on(env: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(env["settings"].tools, "allow_stdio", True)


@pytest.fixture
def people(env: dict[str, Any]) -> dict[str, uuid.UUID]:
    """An engineer (role:engineering) and another person without the role."""
    dsn = env["dsn"]
    ids = {email: _add_person(dsn, email) for email in (ENGINEER, OTHER)}
    add_member(dsn, add_group(dsn, "role", "engineering"), ids[ENGINEER])
    forget()
    return ids


@pytest.fixture
def api() -> Iterator[respx.MockRouter]:
    """The HTTP API the tools call (only `PUBLIC` and 127.0.0.1 are answered)."""
    with respx.mock(assert_all_called=False) as router:
        yield router


def add_http_tool(
    admin: TestClient,
    *,
    name: str = "get_part_price",
    config: dict[str, Any] | None = None,
    allowed: list[str] | None = None,
    secrets: dict[str, str] | None = None,
) -> dict[str, Any]:
    response = admin.post(
        "/api/admin/tools",
        json={
            "kind": "http",
            "name": name,
            "description": "The list price of a part.",
            "config": config
            or {
                "method": "GET",
                "url": PRICE_URL,
                "parameters": {
                    "type": "object",
                    "properties": {"part": {"type": "string"}, "currency": {"type": "string"}},
                    "required": ["part"],
                },
            },
            "allowed": allowed or ["everyone"],
            "secrets": secrets,
        },
    )
    assert response.status_code == 201, response.text
    tool: dict[str, Any] = response.json()
    return tool


def run_test(admin: TestClient, tool_id: str, arguments: dict[str, Any]) -> dict[str, Any]:
    response = admin.post(f"/api/admin/tools/{tool_id}/test", json={"arguments": arguments})
    assert response.status_code == 200, response.text
    result: dict[str, Any] = response.json()
    return result


# --- Check: register both, restrict one, test both -------------------------------------------


def test_check_register_the_cad_mock_and_an_http_tool_restrict_one_and_test_both(
    env: dict[str, Any],
    admin: TestClient,
    stdio_on: None,
    people: dict[str, uuid.UUID],
    api: respx.MockRouter,
) -> None:
    price = api.get(f"https://{PUBLIC}/api/parts/P-100/price").mock(
        return_value=httpx.Response(200, text=PRICE)
    )
    cad = add_mcp_tool(admin, STDIO, "get_revisions")
    patched = admin.patch(f"/api/admin/tools/{cad['id']}", json={"allowed": ["everyone"]})
    assert patched.status_code == 200, patched.text
    http = add_http_tool(admin, allowed=["role:engineering"])
    assert http["allowed"] == ["role:engineering"]

    # The test panel runs both
    tested_cad = run_test(admin, cad["id"], {"id": "A-1042"})
    assert tested_cad["ok"] is True
    assert "Bracket P-100 thickness changed from 4 mm to 5 mm." in tested_cad["result"]
    tested_http = run_test(admin, http["id"], {"part": "P-100"})
    assert tested_http == {"ok": True, "result": PRICE, "duration_ms": tested_http["duration_ms"]}
    assert price.call_count == 1
    audit = query(env["dsn"], "SELECT details FROM audit_log WHERE action = 'tool.test'")
    assert len(audit) == 2
    assert "P-100" not in json.dumps([row["details"] for row in audit])  # never arguments

    # The restricted tool: offered to the engineer, never to the other person
    use_model(env["dsn"], tool_arguments={"get_part_price": {"part": "P-100"}})
    events = ask(env["client"], ENGINEER, QUESTION)
    assert tool_events(events) == [("get_part_price", "running"), ("get_part_price", "done")]
    assert "12.50 EUR" in answer_text(events)
    fake.offered.clear()
    events = ask(env["client"], OTHER, QUESTION)
    assert all("get_part_price" not in names for names in fake.offered)
    assert any("get_revisions" in names for names in fake.offered)
    assert "get_part_price" not in [name for name, _ in tool_events(events)]
    assert price.call_count == 2  # only the engineer's question reached the API


# --- Requests --------------------------------------------------------------------------------


def test_placeholders_are_encoded_and_other_arguments_go_in_the_query(
    admin: TestClient, api: respx.MockRouter
) -> None:
    route = api.get(url__startswith=f"https://{PUBLIC}/api/parts/").mock(
        return_value=httpx.Response(200, text="ok")
    )
    tool = add_http_tool(admin)
    assert run_test(admin, tool["id"], {"part": "A/1 ?x", "currency": "EUR"})["ok"] is True
    sent = route.calls.last.request
    assert sent.url.raw_path == b"/api/parts/A%2F1%20%3Fx/price?currency=EUR"


def test_post_sends_the_other_arguments_as_json_with_headers_and_secrets(
    admin: TestClient, api: respx.MockRouter
) -> None:
    route = api.post(f"https://{PUBLIC}/api/orders/P-100").mock(
        return_value=httpx.Response(201, json={"order": 7})
    )
    tool = add_http_tool(
        admin,
        name="order_part",
        config={
            "method": "POST",
            "url": f"https://{PUBLIC}/api/orders/{{part}}",
            "parameters": {
                "type": "object",
                "properties": {"part": {"type": "string"}, "count": {"type": "integer"}},
            },
            "headers": {"Accept": "application/json"},
        },
        secrets={"Authorization": "Bearer s3cret"},
    )
    assert "s3cret" not in json.dumps(tool)
    result = run_test(admin, tool["id"], {"part": "P-100", "count": 3})
    assert result["ok"] is True
    assert json.loads(result["result"]) == {"order": 7}
    sent = route.calls.last.request
    assert json.loads(sent.content) == {"count": 3}
    assert sent.headers["Authorization"] == "Bearer s3cret"
    assert sent.headers["Accept"] == "application/json"


def test_errors_and_redirects_fail_without_details(
    admin: TestClient, api: respx.MockRouter
) -> None:
    api.get(f"https://{PUBLIC}/api/parts/BAD/price").mock(
        return_value=httpx.Response(500, text="stack trace with s3cret")
    )
    api.get(f"https://{PUBLIC}/api/parts/MOVED/price").mock(
        return_value=httpx.Response(302, headers={"Location": "http://169.254.169.254/"})
    )
    inside = api.get("http://169.254.169.254/").mock(return_value=httpx.Response(200))
    tool = add_http_tool(admin)
    for part in ("BAD", "MOVED"):
        result = run_test(admin, tool["id"], {"part": part})
        assert result["ok"] is False
        assert result["result"] == "The tool failed."
    assert not inside.called  # redirects are never followed


def test_a_missing_argument_for_the_url_fails(admin: TestClient, api: respx.MockRouter) -> None:
    tool = add_http_tool(admin)
    result = run_test(admin, tool["id"], {})
    assert result == {
        "ok": False,
        "result": "The tool failed.",
        "duration_ms": result["duration_ms"],
    }


# --- Private addresses -----------------------------------------------------------------------


def test_private_addresses_are_blocked_unless_the_tool_allows_them(
    admin: TestClient, api: respx.MockRouter
) -> None:
    route = api.get("http://127.0.0.1:8800/health").mock(
        return_value=httpx.Response(200, text="up")
    )
    config: dict[str, Any] = {"url": "http://127.0.0.1:8800/health"}
    tool = add_http_tool(admin, name="intranet_health", config=config)
    result = run_test(admin, tool["id"], {})
    assert result["ok"] is False
    assert "private network" in result["result"]
    assert not route.called
    checked = admin.post(f"/api/admin/tools/{tool['id']}/check").json()
    assert checked["ok"] is False

    allowed = admin.patch(
        f"/api/admin/tools/{tool['id']}", json={"config": {**config, "allow_private_network": True}}
    )
    assert allowed.status_code == 200, allowed.text
    result = run_test(admin, tool["id"], {})
    assert (result["ok"], result["result"]) == (True, "up")
    assert route.called
    assert admin.post(f"/api/admin/tools/{tool['id']}/check").json()["ok"] is True


# --- Settings --------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "config",
    [
        {},  # no url
        {"url": "ftp://example.com/x"},
        {"url": f"https://{PUBLIC}/x", "method": "TRACE"},
        {"url": "https://{host}/x", "parameters": {"type": "object", "properties": {"host": {}}}},
        {"url": f"https://{PUBLIC}/parts/{{part}}"},  # not one of the parameters
        {"url": f"https://{PUBLIC}/parts/{{part id}}"},
        {"url": f"https://{PUBLIC}/x", "headers": {"Host": "inside"}},
        {"url": f"https://{PUBLIC}/x", "headers": {"X-A": "one\ntwo"}},
        {"url": f"https://{PUBLIC}/x", "allow_private_network": "yes"},
        {"url": f"https://{PUBLIC}/x", "body": "unknown setting"},
    ],
)
def test_bad_http_settings_are_refused(admin: TestClient, config: dict[str, Any]) -> None:
    response = admin.post(
        "/api/admin/tools",
        json={"kind": "http", "name": "bad_tool", "description": "x", "config": config},
    )
    assert response.status_code == 400, response.text
    assert response.json()["code"] == "invalid_tool_settings"


def test_secrets_that_are_not_headers_are_refused(admin: TestClient) -> None:
    tool = add_http_tool(admin)
    response = admin.patch(f"/api/admin/tools/{tool['id']}", json={"secrets": {"bad name": "x"}})
    assert response.status_code == 400, response.text


def test_the_test_panel_needs_an_admin_and_an_existing_tool(
    env: dict[str, Any], admin: TestClient, people: dict[str, uuid.UUID]
) -> None:
    missing = admin.post(f"/api/admin/tools/{uuid.uuid4()}/test", json={"arguments": {}})
    assert missing.status_code == 404
    tool = add_http_tool(admin)
    client = sign_in(env["client"], ENGINEER)
    response = client.post(f"/api/admin/tools/{tool['id']}/test", json={"arguments": {}})
    assert response.status_code == 403


# --- Unit: building the request --------------------------------------------------------------


def test_build_request_fills_the_template() -> None:
    config = {"method": "DELETE", "url": "https://x.example/a/{id}?v={v}"}
    assert http_tool.build_request(config, {"id": 5, "v": True, "flag": None, "n": [1]}) == (
        "DELETE",
        "https://x.example/a/5?v=true",
        {"n": "[1]"},
        None,
    )
    put = {"method": "PUT", "url": "https://x.example/a/{id}"}
    assert http_tool.build_request(put, {"id": "é"}) == (
        "PUT",
        "https://x.example/a/%C3%A9",
        {},
        None,
    )
