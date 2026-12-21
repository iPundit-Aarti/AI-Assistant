"""The live tool registry (task 8.1, DESIGN §13, §10.6): the `tools` table, read for one
person.

Only tools that are enabled and allowed for the person's principals are offered to the
model; the condition is in SQL (`allowed && principals`), and a call is checked again
when it runs. A tool nobody may use, or whose `allowed` list is empty, is offered to
nobody (fail closed, AGENTS §2 rule 3). Secrets stay encrypted here; `live.py` decrypts
them just before a call.
"""

from __future__ import annotations

import json
import re
import uuid
from dataclasses import dataclass, field
from typing import Any

import asyncpg

# Names the built-in tools use (§10.6); a live tool can't take one.
BUILT_IN_NAMES = frozenset(
    {"search_knowledge", "get_my_record", "lookup_person_record", "request_human"}
)
# What AI providers accept as a function name.
NAME_PATTERN = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
EMPTY_PARAMETERS: dict[str, Any] = {"type": "object", "properties": {}}

SELECT_TOOLS = (
    "SELECT id, kind, name, description, config, secrets_enc, needs_confirmation FROM tools"
)


@dataclass(frozen=True)
class LiveTool:
    """A tool from the `tools` table, as the chat uses it."""

    id: uuid.UUID
    kind: str  # 'mcp' or 'http'
    name: str
    description: str
    config: dict[str, Any]
    needs_confirmation: bool
    secrets_enc: bytes | None = field(default=None, repr=False)


def is_valid_name(name: str) -> bool:
    """A name AI providers accept, not taken by a built-in tool."""
    return bool(NAME_PATTERN.match(name)) and name not in BUILT_IN_NAMES


def parameters_of(config: dict[str, Any]) -> dict[str, Any]:
    """The JSON schema of the tool's parameters (`config.parameters`), or no parameters."""
    schema = config.get("parameters")
    return schema if isinstance(schema, dict) and schema else dict(EMPTY_PARAMETERS)


def definition(tool: LiveTool) -> dict[str, Any]:
    """The tool as the model sees it (OpenAI function format, as the built-in tools)."""
    return {
        "type": "function",
        "function": {
            "name": tool.name,
            "description": tool.description,
            "parameters": parameters_of(tool.config),
        },
    }


async def allowed_tools(conn: asyncpg.Connection, principals: frozenset[str]) -> list[LiveTool]:
    """The enabled tools the person may use, by name."""
    rows = await conn.fetch(
        f"{SELECT_TOOLS} WHERE enabled AND allowed && $1::text[] ORDER BY name",
        sorted(principals),
    )
    return [tool_from_row(row) for row in rows]


async def allowed_tool(
    conn: asyncpg.Connection, name: str, principals: frozenset[str]
) -> LiveTool | None:
    """The tool called `name` if it is enabled and the person may use it, else None."""
    row = await conn.fetchrow(
        f"{SELECT_TOOLS} WHERE name = $1 AND enabled AND allowed && $2::text[]",
        name,
        sorted(principals),
    )
    return tool_from_row(row) if row is not None else None


def tool_from_row(row: asyncpg.Record) -> LiveTool:
    """A `tools` row (the `SELECT_TOOLS` columns) as a LiveTool."""
    config = row["config"]
    if isinstance(config, str):  # asyncpg returns jsonb as text without a codec
        config = json.loads(config)
    return LiveTool(
        id=row["id"],
        kind=row["kind"],
        name=row["name"],
        description=row["description"],
        config=config if isinstance(config, dict) else {},
        needs_confirmation=row["needs_confirmation"],
        secrets_enc=row["secrets_enc"],
    )
