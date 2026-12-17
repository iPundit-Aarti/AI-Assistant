"""MCP client and the CAD mock (task 8.2 Check, DESIGN §13):

- connecting the mock lists three tools;
- "what changed in the latest revision of assembly A-1042?" calls the right tool and the
  answer uses its result (the developer's decision 2026-12-17: tool results are not
  numbered citations; the answer is built from the `<tool_result>`).

Plus: both transports (stdio and streamable HTTP), the health check, MCP errors going back
to the model, secrets as headers or environment, and stdio refused unless
`tools.allow_stdio` is on. The mock (`examples/mcp-cad-mock/server.py`) is started with
this Python; nothing outside this machine is called. The answering model is the fake
`echo` model, which calls the tool the question names and repeats everything it was sent.
"""

# The `env` and `admin` fixtures are imported and used as arguments.
# ruff: noqa: F811

from __future__ import annotations

import asyncio
import socket
import subprocess
import sys
import time
import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from lumen.access.principals import forget
from lumen.llm import fake
from lumen.tools import mcp_client
from lumen.tools.registry import LiveTool

from .test_access_admin import add_group, add_member
from .test_admin_api import (  # noqa: F401 (fixtures)
    admin,
    env,
    query,
)
from .test_personal_tools import _add_person, answer_text, ask, tool_events, use_model

MOCK = Path(__file__).resolve().parents[3] / "examples" / "mcp-cad-mock" / "server.py"
STDIO = {"command": sys.executable, "args": [str(MOCK)]}
ENGINEER = "engineer@example.com"
QUESTION = "What changed in the latest revision of assembly A-1042? (get_revisions)"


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
    """Local MCP commands allowed (as in a local run)."""
    monkeypatch.setattr(env["settings"].tools, "allow_stdio", True)


@pytest.fixture
def engineer(env: dict[str, Any]) -> uuid.UUID:
    dsn = env["dsn"]
    person = _add_person(dsn, ENGINEER)
    add_member(dsn, add_group(dsn, "role", "engineering"), person)
    forget()
    return person


@pytest.fixture(scope="module")
def http_mock() -> Iterator[str]:
    """The mock over streamable HTTP on a free local port; its URL."""
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    process = subprocess.Popen(  # noqa: S603 (this Python and the mock, no input)
        [sys.executable, str(MOCK), "--http", "--port", str(port)],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    url = f"http://127.0.0.1:{port}/mcp"
    deadline = time.monotonic() + 30
    try:
        while True:
            try:
                httpx.get(url, timeout=1)
                break
            except httpx.TransportError:
                assert process.poll() is None, "the mock stopped"
                assert time.monotonic() < deadline, "the mock didn't start"
                time.sleep(0.2)
        yield url
    finally:
        process.terminate()
        process.wait(timeout=10)


def remote_tools(admin: TestClient, server: dict[str, Any]) -> list[dict[str, Any]]:
    response = admin.post("/api/admin/tools/mcp/tools", json=server)
    assert response.status_code == 200, response.text
    tools: list[dict[str, Any]] = response.json()
    return tools


def add_mcp_tool(
    admin: TestClient, server: dict[str, Any], remote: str = "get_revisions"
) -> dict[str, Any]:
    """Register the mock's `remote` tool with the parameters the listing gave."""
    listed = {tool["name"]: tool for tool in remote_tools(admin, server)}
    response = admin.post(
        "/api/admin/tools",
        json={
            "kind": "mcp",
            "name": remote,
            "description": listed[remote]["description"],
            "config": {**server, "tool": remote, "parameters": listed[remote]["parameters"]},
            "allowed": ["role:engineering"],
        },
    )
    assert response.status_code == 201, response.text
    tool: dict[str, Any] = response.json()
    return tool


# --- Check: connecting the mock lists three tools --------------------------------------------


def test_check_connecting_the_mock_lists_three_tools(admin: TestClient, stdio_on: None) -> None:
    tools = remote_tools(admin, STDIO)
    assert sorted(tool["name"] for tool in tools) == [
        "get_assembly",
        "get_revisions",
        "search_parts",
    ]
    revisions = next(tool for tool in tools if tool["name"] == "get_revisions")
    assert revisions["description"]
    assert revisions["parameters"]["type"] == "object"
    assert "id" in revisions["parameters"]["properties"]


def test_check_the_mock_lists_three_tools_over_streamable_http(
    admin: TestClient, http_mock: str
) -> None:
    tools = remote_tools(admin, {"url": http_mock})
    assert len(tools) == 3


# --- Check: the question calls the right tool and uses its result ----------------------------


def test_check_the_revision_question_calls_get_revisions_and_uses_its_result(
    env: dict[str, Any], admin: TestClient, stdio_on: None, engineer: uuid.UUID
) -> None:
    for remote in ("search_parts", "get_assembly", "get_revisions"):
        add_mcp_tool(admin, STDIO, remote)
    use_model(env["dsn"], tool_arguments={"get_revisions": {"id": "A-1042"}})
    events = ask(env["client"], ENGINEER, QUESTION)
    # The answering call is offered all three (the helper call before it gets no tools).
    mock_tools = {"search_parts", "get_assembly", "get_revisions"}
    assert any(mock_tools <= set(names) for names in fake.offered)
    assert tool_events(events) == [("get_revisions", "running"), ("get_revisions", "done")]
    text = answer_text(events)
    assert '<tool_result name="get_revisions">' in text
    assert "Bracket P-100 thickness changed from 4 mm to 5 mm." in text
    audit = query(env["dsn"], "SELECT details FROM audit_log WHERE action = 'tool.call'")
    assert len(audit) == 1
    assert "A-1042" not in str(audit[0]["details"])  # never the arguments or the result


def test_the_question_works_over_streamable_http(
    env: dict[str, Any], admin: TestClient, engineer: uuid.UUID, http_mock: str
) -> None:
    add_mcp_tool(admin, {"url": http_mock})
    use_model(env["dsn"], tool_arguments={"get_revisions": {"id": "A-1042"}})
    events = ask(env["client"], ENGINEER, QUESTION)
    assert tool_events(events) == [("get_revisions", "running"), ("get_revisions", "done")]
    assert "Bolts changed from M6 to M8 (P-101)." in answer_text(events)


def test_an_error_from_the_server_goes_back_to_the_model_without_details(
    env: dict[str, Any], admin: TestClient, stdio_on: None, engineer: uuid.UUID
) -> None:
    add_mcp_tool(admin, STDIO)
    use_model(env["dsn"], tool_arguments={"get_revisions": {"id": "NOPE-1"}})
    events = ask(env["client"], ENGINEER, QUESTION)
    assert tool_events(events) == [("get_revisions", "running"), ("get_revisions", "failed")]
    text = answer_text(events)
    assert "The tool failed." in text
    assert "NOPE-1" not in text.split('<tool_result name="get_revisions">', 1)[1]


# --- Health check ----------------------------------------------------------------------------


def test_the_health_check_connects_and_finds_the_tool(
    env: dict[str, Any], admin: TestClient, stdio_on: None
) -> None:
    tool = add_mcp_tool(admin, STDIO)
    response = admin.post(f"/api/admin/tools/{tool['id']}/check")
    assert response.status_code == 200, response.text
    assert response.json()["ok"] is True
    # The server no longer has the tool the row names
    changed = admin.patch(
        f"/api/admin/tools/{tool['id']}", json={"config": {**STDIO, "tool": "gone"}}
    )
    assert changed.status_code == 200, changed.text
    checked = admin.post(f"/api/admin/tools/{tool['id']}/check").json()
    assert checked["ok"] is False
    assert "gone" in checked["message"]


def test_the_health_check_reports_a_server_that_does_not_answer(
    admin: TestClient, stdio_on: None
) -> None:
    response = admin.post(
        "/api/admin/tools",
        json={
            "kind": "mcp",
            "name": "nothing_there",
            "description": "No server.",
            "config": {"url": "http://127.0.0.1:9/mcp", "tool": "x"},
        },
    )
    assert response.status_code == 201, response.text
    checked = admin.post(f"/api/admin/tools/{response.json()['id']}/check").json()
    assert checked["ok"] is False
    assert checked["message"]


def test_listing_a_server_that_does_not_answer_says_so(admin: TestClient) -> None:
    response = admin.post("/api/admin/tools/mcp/tools", json={"url": "http://127.0.0.1:9/mcp"})
    assert response.status_code == 502, response.text
    assert response.json()["code"] == "mcp_unavailable"


# --- stdio only when allowed -----------------------------------------------------------------


def test_stdio_servers_are_refused_unless_allowed(
    env: dict[str, Any], admin: TestClient, engineer: uuid.UUID, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert env["settings"].tools.allow_stdio is False  # the default
    listed = admin.post("/api/admin/tools/mcp/tools", json=STDIO)
    assert listed.status_code == 400, listed.text
    created = admin.post(
        "/api/admin/tools",
        json={"kind": "mcp", "name": "get_revisions", "description": "x", "config": STDIO},
    )
    assert created.status_code == 400, created.text
    # Registered while allowed, then switched off: it no longer runs
    monkeypatch.setattr(env["settings"].tools, "allow_stdio", True)
    add_mcp_tool(admin, STDIO)
    monkeypatch.setattr(env["settings"].tools, "allow_stdio", False)
    use_model(env["dsn"], tool_arguments={"get_revisions": {"id": "A-1042"}})
    events = ask(env["client"], ENGINEER, QUESTION)
    assert tool_events(events) == [("get_revisions", "running"), ("get_revisions", "failed")]


@pytest.mark.parametrize(
    "config",
    [
        {},
        {"url": "ftp://cad.example.com/mcp"},
        {"url": "http://cad.example.com/mcp", "command": "python"},
        {"url": "http://cad.example.com/mcp", "args": ["x"]},
        {"command": "python", "args": "server.py"},
        {"url": "http://cad.example.com/mcp", "tool": ""},
    ],
)
def test_bad_mcp_settings_are_refused(
    admin: TestClient, stdio_on: None, config: dict[str, Any]
) -> None:
    response = admin.post(
        "/api/admin/tools",
        json={"kind": "mcp", "name": "bad_tool", "description": "x", "config": config},
    )
    assert response.status_code == 400, response.text


# --- Secrets ---------------------------------------------------------------------------------


def test_secrets_go_as_headers_or_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    secret = {"Authorization": "Bearer s3cret"}
    seen: dict[str, Any] = {}
    real = mcp_client.http_client

    def capture(headers: dict[str, str] | None) -> Any:
        seen["headers"] = headers
        return real(headers)

    monkeypatch.setattr(mcp_client, "http_client", capture)
    config = {"url": "http://127.0.0.1:9/mcp", "tool": "x"}
    tool = LiveTool(uuid.uuid4(), "mcp", "x", "x", config, needs_confirmation=False)
    with pytest.raises(Exception):  # noqa: B017 (nothing answers; only the headers matter)
        asyncio.run(asyncio.wait_for(mcp_client.call_tool(tool, {}, secret), 10))
    assert seen["headers"] == secret
    parameters = mcp_client.stdio_parameters(mcp_client.server_of(STDIO), secret)
    assert parameters.env is not None
    assert parameters.env["Authorization"] == "Bearer s3cret"
    assert mcp_client.stdio_parameters(mcp_client.server_of(STDIO), {}).env is None
