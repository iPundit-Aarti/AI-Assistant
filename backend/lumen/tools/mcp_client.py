"""MCP servers as live tools (task 8.2, DESIGN §13).

A tool row of kind `mcp` names one tool of one MCP server. Its `config`:

- `url`: the server's streamable HTTP address (`http(s)://…/mcp`), **or**
- `command` and `args`: a local command Lumen starts and talks to over stdin/stdout
  (stdio). Only when `tools.allow_stdio` is on (local runs): it runs a program on the
  Lumen machine.
- `tool`: the tool's name on the server (default: the row's name, which the model sees);
- `parameters`: the tool's JSON schema, copied from the listing (`list_tools`).

Secrets go to the server as HTTP headers (`{"Authorization": "Bearer …"}`), or to a
stdio command as environment variables. Each call opens its own connection and closes it
afterwards (simple; v1 has few tool calls). Errors never carry the server's details back
(they may contain arguments or secrets).
"""

from __future__ import annotations

import asyncio
import json
import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any

import httpx2
from mcp import Client, StdioServerParameters
from mcp.client.stdio import get_default_environment, stdio_client
from mcp.client.streamable_http import streamable_http_client
from mcp.types import CallToolResult, TextContent

from lumen.tools.registry import LiveTool

CONNECT_SECONDS = 20.0  # listing and health checks; calls use the 20 s limit in live.py
MAX_ARGS = 50
MAX_TOOL_NAME = 128
MAX_PAGES = 20  # tool listing pages read at most


class ToolFailed(Exception):
    """The server answered the call with an error (its text isn't passed on)."""


@dataclass(frozen=True)
class Server:
    """Where an MCP server is: a URL, or a local command (stdio)."""

    url: str | None
    command: str | None
    args: tuple[str, ...] = ()


@dataclass(frozen=True)
class RemoteTool:
    """A tool as the server lists it."""

    name: str
    description: str
    parameters: dict[str, Any]


def server_of(config: dict[str, Any]) -> Server:
    """The server in a tool's `config`; ValueError if the settings are wrong."""
    url, command, args = config.get("url"), config.get("command"), config.get("args")
    if (url is None) == (command is None):
        raise ValueError('give either "url" (streamable HTTP) or "command" (stdio)')
    if url is not None:
        if not isinstance(url, str) or not url.startswith(("http://", "https://")):
            raise ValueError('"url" must start with http:// or https://')
        if args is not None:
            raise ValueError('"args" only goes with "command"')
        return Server(url=url, command=None)
    if not isinstance(command, str) or not command.strip():
        raise ValueError('"command" must be the program to start')
    if args is None:
        args = []
    if not isinstance(args, list) or not all(isinstance(arg, str) for arg in args):
        raise ValueError('"args" must be a list of text values')
    if len(args) > MAX_ARGS:
        raise ValueError(f'at most {MAX_ARGS} "args"')
    return Server(url=None, command=command.strip(), args=tuple(args))


def uses_stdio(config: dict[str, Any]) -> bool:
    """The tool's server is a local command."""
    return config.get("command") is not None


def check_config(config: dict[str, Any], *, allow_stdio: bool) -> None:
    """Refuse wrong MCP settings (ValueError, the message says what to fix)."""
    server = server_of(config)
    if server.command is not None and not allow_stdio:
        raise ValueError(
            "local MCP commands (stdio) are switched off; use the server's URL, or set "
            "tools.allow_stdio in the config file for local runs"
        )
    tool = config.get("tool")
    if tool is not None and (
        not isinstance(tool, str) or not tool.strip() or len(tool) > MAX_TOOL_NAME
    ):
        raise ValueError(f'"tool" must be the tool\'s name on the server (1-{MAX_TOOL_NAME})')


def http_client(headers: dict[str, str] | None) -> httpx2.AsyncClient:
    """The HTTP client for a streamable HTTP server (secrets as headers). Timeouts as the
    MCP SDK's own; the whole call is limited to 20 s by `live.py` anyway. No redirects:
    the MCP transport follows them within the server's origin itself."""
    return httpx2.AsyncClient(headers=headers, timeout=httpx2.Timeout(30.0, read=300.0))


def stdio_parameters(server: Server, secrets: dict[str, str]) -> StdioServerParameters:
    """How to start a stdio server; secrets are added to the usual environment."""
    env = {**get_default_environment(), **secrets} if secrets else None
    return StdioServerParameters(command=server.command or "", args=list(server.args), env=env)


@asynccontextmanager
async def connect(server: Server, secrets: dict[str, str]) -> AsyncIterator[Client]:
    """An open MCP session with the server."""
    if server.url is not None:
        async with http_client(secrets or None) as http:
            transport = streamable_http_client(server.url, http_client=http)
            async with Client(transport, cache=None) as client:
                yield client
        return
    with open(os.devnull, "w") as quiet:  # noqa: ASYNC230 (opening devnull doesn't block)
        # The server's own log (stderr) isn't Lumen's: it may contain anything.
        transport = stdio_client(stdio_parameters(server, secrets), errlog=quiet)
        async with Client(transport, cache=None) as client:
            yield client


async def list_tools(server: Server, secrets: dict[str, str]) -> list[RemoteTool]:
    """The server's tools, by name."""
    found: list[RemoteTool] = []
    async with connect(server, secrets) as client:
        cursor: str | None = None
        for _ in range(MAX_PAGES):
            page = await client.list_tools(cursor=cursor)
            found += [
                RemoteTool(
                    name=tool.name,
                    description=tool.description or tool.title or "",
                    parameters=dict(tool.input_schema),
                )
                for tool in page.tools
            ]
            cursor = page.next_cursor
            if not cursor:
                break
    return sorted(found, key=lambda tool: tool.name)


def remote_name(tool: LiveTool) -> str:
    """The tool's name on its server."""
    name = tool.config.get("tool")
    return name if isinstance(name, str) and name.strip() else tool.name


async def call_tool(tool: LiveTool, arguments: dict[str, Any], secrets: dict[str, str]) -> str:
    """Call the tool on its server; the result as text (`live.CALLERS["mcp"]`)."""
    async with connect(server_of(tool.config), secrets) as client:
        result = await client.call_tool(remote_name(tool), arguments)
    return result_text(result)


def result_text(result: CallToolResult) -> str:
    """A call's result as text for the model: its text parts, else its structured
    content as JSON. ToolFailed if the server reported an error."""
    if result.is_error:
        raise ToolFailed
    parts = [
        part.text if isinstance(part, TextContent) else f"[{part.type} not shown]"
        for part in result.content
    ]
    if not any(isinstance(part, TextContent) for part in result.content):
        if result.structured_content is not None:
            return json.dumps(result.structured_content, ensure_ascii=False)
    return "\n".join(parts)


async def check_tool(tool: LiveTool, secrets: dict[str, str]) -> str | None:
    """The health check: None if the server answers and has the tool, else what's wrong."""
    try:
        listing = list_tools(server_of(tool.config), secrets)
        names = [found.name for found in await asyncio.wait_for(listing, CONNECT_SECONDS)]
    except ValueError as error:
        return f"The settings are wrong: {error}."
    except Exception:  # noqa: BLE001 (any failure means "not reachable"; no details)
        return "Couldn't connect to the MCP server, or it didn't answer."
    name = remote_name(tool)
    if name not in names:
        return f"The server has no tool called “{name}”."
    return None
