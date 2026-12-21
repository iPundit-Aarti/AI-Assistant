"""Live tools (task 8.1, DESIGN §5.5, §13): `/api/admin/tools…`.

An admin registers a tool (`kind` `mcp` or `http`, a name the model calls it by, a
description the model reads, and its `config`: MCP url or command; HTTP method, url and
the JSON schema of its parameters in `config.parameters`). For each tool the admin sets
who may use it (`allowed` principals; tools use a service account in v1, so restrict
sensitive ones by role, assumption A8), whether each call needs the person's
confirmation (on for anything that creates, changes or deletes data), and whether it is
enabled. Secrets (API keys, tokens) are stored encrypted with the `secrets` key and never
returned.

Task 8.2: `POST /api/admin/tools/mcp/tools` connects to an MCP server and lists its tools
(name, description, parameters) so the admin can register the ones to use;
`POST /api/admin/tools/{id}/check` is the health check. MCP settings are checked when a
tool is saved (`mcp_client.check_config`); a local command (stdio) only with
`tools.allow_stdio`.

Task 8.3: HTTP tools (`http_tool.py`; settings checked when saved, private addresses
blocked unless `config.allow_private_network`), the health check for them (settings and
address, no request sent), and `POST /api/admin/tools/{id}/test`, the portal's test panel.
"""

from __future__ import annotations

import asyncio
import json
import uuid
from typing import Annotated, Any, Literal

import asyncpg
from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, Field, field_validator

from lumen import audit
from lumen.access.principals import PrincipalError, parse_principals
from lumen.api.deps import (
    Conflict,
    NotFound,
    SignedIn,
    admin_connection,
    require_admin,
    settings_of,
)
from lumen.config import Settings
from lumen.crypto.box import Box, load_box
from lumen.errors import LumenError
from lumen.ids import uuid7
from lumen.tools import http_tool, mcp_client, registry
from lumen.tools.live import run_test_call, secrets_of
from lumen.tools.registry import BUILT_IN_NAMES, NAME_PATTERN

router = APIRouter(prefix="/api/admin/tools", tags=["admin: tools"])
Admin = Annotated[SignedIn, Depends(require_admin)]
Conn = Annotated[asyncpg.Connection, Depends(admin_connection)]

MAX_DESCRIPTION = 1000
MAX_CONFIG_CHARACTERS = 20_000
MAX_SECRETS = 20

SELECT_TOOLS = (
    "SELECT id, kind, name, description, config, secrets_enc IS NOT NULL AS has_secrets, "
    "allowed, needs_confirmation, enabled FROM tools"
)
# One fixed statement per column the portal may change.
UPDATE_COLUMN = {
    "name": "UPDATE tools SET name = $2 WHERE id = $1",
    "description": "UPDATE tools SET description = $2 WHERE id = $1",
    "config": "UPDATE tools SET config = $2::jsonb WHERE id = $1",
    "secrets_enc": "UPDATE tools SET secrets_enc = $2 WHERE id = $1",
    "allowed": "UPDATE tools SET allowed = $2 WHERE id = $1",
    "needs_confirmation": "UPDATE tools SET needs_confirmation = $2 WHERE id = $1",
    "enabled": "UPDATE tools SET enabled = $2 WHERE id = $1",
}


class InvalidToolSettings(LumenError):
    code = "invalid_tool_settings"
    status = 400


class McpUnavailable(LumenError):
    code = "mcp_unavailable"
    status = 502


def _check_mcp(settings: Settings, config: dict[str, Any]) -> None:
    """Refuse wrong MCP settings, and local commands unless `tools.allow_stdio` is on."""
    try:
        mcp_client.check_config(config, allow_stdio=settings.tools.allow_stdio)
    except ValueError as error:
        raise InvalidToolSettings(f"The MCP settings are wrong: {error}.") from None


def _check_http(config: dict[str, Any] | None, secrets: dict[str, str] | None) -> None:
    """Refuse wrong HTTP tool settings, and secrets that can't be sent as headers."""
    try:
        if config is not None:
            http_tool.check_config(config)
        if secrets:
            http_tool.check_secrets(secrets)
    except ValueError as error:
        raise InvalidToolSettings(f"The HTTP tool settings are wrong: {error}.") from None


def _check_kind(
    settings: Settings, kind: str, config: dict[str, Any] | None, secrets: dict[str, str] | None
) -> None:
    """Check the settings of a tool of this kind (those given)."""
    if kind == "http":
        _check_http(config, secrets)
    elif config is not None:
        _check_mcp(settings, config)


def _check_name(name: str) -> str:
    name = name.strip()
    if not NAME_PATTERN.match(name):
        raise ValueError("use 1-64 letters, digits, '_' or '-' (no spaces)")
    if name in BUILT_IN_NAMES:
        raise ValueError(f"{name!r} is the name of a built-in tool")
    return name


def _check_config(config: dict[str, Any]) -> dict[str, Any]:
    if len(json.dumps(config)) > MAX_CONFIG_CHARACTERS:
        raise ValueError(f"the settings are too long (at most {MAX_CONFIG_CHARACTERS} characters)")
    parameters = config.get("parameters")
    if parameters is not None and (
        not isinstance(parameters, dict) or parameters.get("type") != "object"
    ):
        raise ValueError('"parameters" must be a JSON schema with "type": "object"')
    return config


def _check_allowed(values: list[str]) -> list[str]:
    try:
        return parse_principals(values)
    except PrincipalError as error:
        raise ValueError(str(error)) from None


def _check_secrets(values: dict[str, str]) -> dict[str, str]:
    if len(values) > MAX_SECRETS:
        raise ValueError(f"at most {MAX_SECRETS} secrets")
    return values


class ToolIn(BaseModel):
    kind: Literal["mcp", "http"]
    name: str = Field(min_length=1, max_length=64)
    description: str = Field(min_length=1, max_length=MAX_DESCRIPTION)
    config: dict[str, Any] = Field(default_factory=dict)
    secrets: dict[str, str] | None = None  # stored encrypted, never returned
    allowed: list[str] = Field(default_factory=lambda: ["everyone"])
    needs_confirmation: bool = False
    enabled: bool = True

    @field_validator("name")
    @classmethod
    def _name(cls, value: str) -> str:
        return _check_name(value)

    @field_validator("config")
    @classmethod
    def _config(cls, value: dict[str, Any]) -> dict[str, Any]:
        return _check_config(value)

    @field_validator("allowed")
    @classmethod
    def _allowed(cls, value: list[str]) -> list[str]:
        return _check_allowed(value)

    @field_validator("secrets")
    @classmethod
    def _secrets(cls, value: dict[str, str] | None) -> dict[str, str] | None:
        return None if value is None else _check_secrets(value)


class ToolChange(BaseModel):
    """What to change; a field left out (or null) stays as it is. `secrets` replaces all
    secrets; `{}` removes them."""

    name: str | None = Field(default=None, min_length=1, max_length=64)
    description: str | None = Field(default=None, min_length=1, max_length=MAX_DESCRIPTION)
    config: dict[str, Any] | None = None
    secrets: dict[str, str] | None = None
    allowed: list[str] | None = None
    needs_confirmation: bool | None = None
    enabled: bool | None = None

    @field_validator("name")
    @classmethod
    def _name(cls, value: str | None) -> str | None:
        return None if value is None else _check_name(value)

    @field_validator("config")
    @classmethod
    def _config(cls, value: dict[str, Any] | None) -> dict[str, Any] | None:
        return None if value is None else _check_config(value)

    @field_validator("allowed")
    @classmethod
    def _allowed(cls, value: list[str] | None) -> list[str] | None:
        return None if value is None else _check_allowed(value)

    @field_validator("secrets")
    @classmethod
    def _secrets(cls, value: dict[str, str] | None) -> dict[str, str] | None:
        return None if value is None else _check_secrets(value)


class McpServerIn(BaseModel):
    """An MCP server to list: `url` (streamable HTTP) or `command` and `args` (stdio).
    `secrets` (headers or environment) are used for this call only, never stored."""

    url: str | None = Field(default=None, max_length=2000)
    command: str | None = Field(default=None, max_length=1000)
    args: list[str] | None = None
    secrets: dict[str, str] | None = None

    @field_validator("secrets")
    @classmethod
    def _secrets(cls, value: dict[str, str] | None) -> dict[str, str] | None:
        return None if value is None else _check_secrets(value)


class McpToolOut(BaseModel):
    name: str
    description: str
    parameters: dict[str, Any]  # JSON schema; copy into the tool's `config.parameters`


class ToolCheckOut(BaseModel):
    ok: bool
    message: str


class ToolTestIn(BaseModel):
    """The arguments to run the tool with, as the model would send them."""

    arguments: dict[str, Any] = Field(default_factory=dict)

    @field_validator("arguments")
    @classmethod
    def _arguments(cls, value: dict[str, Any]) -> dict[str, Any]:
        if len(json.dumps(value)) > MAX_CONFIG_CHARACTERS:
            raise ValueError(f"at most {MAX_CONFIG_CHARACTERS} characters of arguments")
        return value


class ToolTestOut(BaseModel):
    """What the model would get: cut and screened for personal data."""

    ok: bool
    result: str
    duration_ms: int


class ToolOut(BaseModel):
    id: uuid.UUID
    kind: str
    name: str
    description: str
    config: dict[str, Any]
    has_secrets: bool
    allowed: list[str]
    needs_confirmation: bool
    enabled: bool


def _out(row: asyncpg.Record) -> ToolOut:
    config = row["config"]
    if isinstance(config, str):
        config = json.loads(config)
    return ToolOut(
        id=row["id"],
        kind=row["kind"],
        name=row["name"],
        description=row["description"],
        config=config if isinstance(config, dict) else {},
        has_secrets=row["has_secrets"],
        allowed=list(row["allowed"]),
        needs_confirmation=row["needs_confirmation"],
        enabled=row["enabled"],
    )


def _sealed(box: Box, values: dict[str, str]) -> bytes | None:
    if not values:
        return None
    return box.encrypt("secrets", json.dumps(values).encode("utf-8"))


async def _row(conn: asyncpg.Connection, tool_id: uuid.UUID) -> asyncpg.Record:
    row = await conn.fetchrow(SELECT_TOOLS + " WHERE id = $1", tool_id)
    if row is None:
        raise NotFound("This tool doesn't exist.")
    return row


@router.get("", response_model=list[ToolOut])
async def list_tools(admin: Admin, conn: Conn) -> list[ToolOut]:
    """All tools, by name (secrets never included)."""
    return [_out(row) for row in await conn.fetch(SELECT_TOOLS + " ORDER BY name")]


@router.post("", status_code=201, response_model=ToolOut)
async def create_tool(body: ToolIn, request: Request, admin: Admin, conn: Conn) -> ToolOut:
    """Register a tool. 409 if the name is taken."""
    _check_kind(settings_of(request), body.kind, body.config, body.secrets)
    tool_id = uuid7()
    async with conn.transaction():
        box = await load_box(conn, settings_of(request))
        try:
            await conn.execute(
                "INSERT INTO tools (id, kind, name, description, config, secrets_enc, allowed, "
                "needs_confirmation, enabled) VALUES ($1, $2, $3, $4, $5::jsonb, $6, $7, $8, $9)",
                tool_id,
                body.kind,
                body.name,
                body.description.strip(),
                json.dumps(body.config),
                _sealed(box, body.secrets or {}),
                body.allowed,
                body.needs_confirmation,
                body.enabled,
            )
        except asyncpg.UniqueViolationError:
            raise Conflict("A tool with this name already exists.") from None
        await audit.write(
            conn,
            admin.id,
            "tool.create",
            target=f"tool:{tool_id}",
            details={
                "name": body.name,
                "kind": body.kind,
                "allowed": body.allowed,
                "needs_confirmation": body.needs_confirmation,
                "enabled": body.enabled,
            },  # never the secrets
        )
        row = await _row(conn, tool_id)
    return _out(row)


@router.get("/{tool_id}", response_model=ToolOut)
async def get_tool(tool_id: uuid.UUID, admin: Admin, conn: Conn) -> ToolOut:
    """One tool (without its secrets)."""
    return _out(await _row(conn, tool_id))


@router.patch("/{tool_id}", response_model=ToolOut)
async def update_tool(
    tool_id: uuid.UUID, body: ToolChange, request: Request, admin: Admin, conn: Conn
) -> ToolOut:
    """Change a tool. 409 if the new name is taken."""
    changes = {key: value for key, value in body.model_dump().items() if value is not None}
    columns: dict[str, Any] = {}
    for key in ("name", "allowed", "needs_confirmation", "enabled"):
        if key in changes:
            columns[key] = changes[key]
    if "description" in changes:
        columns["description"] = changes["description"].strip()
    if "config" in changes:
        columns["config"] = json.dumps(changes["config"])
    async with conn.transaction():
        row = await _row(conn, tool_id)
        _check_kind(
            settings_of(request), row["kind"], changes.get("config"), changes.get("secrets")
        )
        if "secrets" in changes:
            box = await load_box(conn, settings_of(request))
            columns["secrets_enc"] = _sealed(box, changes["secrets"])
        try:
            for column, value in columns.items():
                await conn.execute(UPDATE_COLUMN[column], tool_id, value)
        except asyncpg.UniqueViolationError:
            raise Conflict("A tool with this name already exists.") from None
        await audit.write(
            conn,
            admin.id,
            "tool.update",
            target=f"tool:{tool_id}",
            details={"changed": sorted("secrets" if c == "secrets_enc" else c for c in columns)},
        )
        row = await _row(conn, tool_id)
    return _out(row)


@router.post("/mcp/tools", response_model=list[McpToolOut])
async def list_mcp_tools(body: McpServerIn, request: Request, admin: Admin) -> list[McpToolOut]:
    """Connect to an MCP server and list its tools (changes nothing). 502 if it can't be
    reached or doesn't answer in time."""
    config = body.model_dump(exclude={"secrets"}, exclude_none=True)
    _check_mcp(settings_of(request), config)
    server = mcp_client.server_of(config)
    try:
        found = await asyncio.wait_for(
            mcp_client.list_tools(server, body.secrets or {}), mcp_client.CONNECT_SECONDS
        )
    except Exception:  # noqa: BLE001 (no details: they may contain the URL's secrets)
        raise McpUnavailable("Couldn't connect to the MCP server, or it didn't answer.") from None
    return [McpToolOut(name=t.name, description=t.description, parameters=t.parameters)
            for t in found]  # fmt: skip


@router.post("/{tool_id}/check", response_model=ToolCheckOut)
async def check_tool(
    tool_id: uuid.UUID, request: Request, admin: Admin, conn: Conn
) -> ToolCheckOut:
    """The health check: the tool's server answers and still has the tool."""
    row = await conn.fetchrow(registry.SELECT_TOOLS + " WHERE id = $1", tool_id)
    if row is None:
        raise NotFound("This tool doesn't exist.")
    tool = registry.tool_from_row(row)
    if tool.kind == "http":
        problem = await http_tool.check_tool(tool)
        return ToolCheckOut(
            ok=problem is None,
            message=problem or "The settings are right and the address may be called.",
        )
    settings = settings_of(request)
    if mcp_client.uses_stdio(tool.config) and not settings.tools.allow_stdio:
        return ToolCheckOut(ok=False, message="Local MCP commands (stdio) are switched off.")
    secrets = secrets_of(await load_box(conn, settings), tool)
    problem = await mcp_client.check_tool(tool, secrets)
    return ToolCheckOut(
        ok=problem is None, message=problem or "The server answers and has the tool."
    )


@router.post("/{tool_id}/test", response_model=ToolTestOut)
async def test_tool(
    tool_id: uuid.UUID, body: ToolTestIn, request: Request, admin: Admin, conn: Conn
) -> ToolTestOut:
    """The test panel: run the tool once with these arguments (also when it is switched
    off). The result is cut and screened as in a chat; audited as `tool.test`."""
    row = await conn.fetchrow(registry.SELECT_TOOLS + " WHERE id = $1", tool_id)
    if row is None:
        raise NotFound("This tool doesn't exist.")
    settings = settings_of(request)
    box = await load_box(conn, settings)
    output, duration_ms = await run_test_call(
        conn, settings, box, registry.tool_from_row(row), body.arguments, admin.id
    )
    return ToolTestOut(ok=output.ok, result=output.text, duration_ms=duration_ms)


@router.delete("/{tool_id}", status_code=204)
async def delete_tool(tool_id: uuid.UUID, admin: Admin, conn: Conn) -> Response:
    """Delete a tool; it is no longer offered from the next question on."""
    async with conn.transaction():
        await _row(conn, tool_id)
        await conn.execute("DELETE FROM tools WHERE id = $1", tool_id)
        await audit.write(conn, admin.id, "tool.delete", target=f"tool:{tool_id}")
    return Response(status_code=204)
