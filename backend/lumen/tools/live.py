"""Running a live tool call (task 8.1, DESIGN §13 steps 1, 3 and 4).

1. Check again that the tool is enabled and allowed for the person (a call to a tool
   that isn't is refused, and the model is told so).
2. (The turn asks for confirmation first when the tool needs it; `confirm.py`.)
3. Call the tool with a 20 s timeout; cut the result to 6,000 tokens; screen it for
   personal data and replace what is found with labels (the `redact` policy, §8.4). If
   the result can't be screened, it isn't used (fail closed).
4. The caller wraps the result in `<tool_result>`. Every call is audited as `tool.call`:
   the tool, the person, success and duration, never the arguments or the result
   (AGENTS §2 rule 6).

How a tool is reached depends on its kind: `CALLERS` maps a kind to the function that
calls it: `mcp` (task 8.2, `mcp_client.py`) and `http` (task 8.3, `http_tool.py`). A
tool of a kind without a caller is refused, and so is an MCP tool started as a local
command (stdio) while `tools.allow_stdio` is off.

`test_tool` is the portal's test panel (task 8.3): an admin runs one tool with arguments
they type, through the same limits, cut and screening; audited as `tool.test`.
"""

from __future__ import annotations

import asyncio
import json
import time
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

import asyncpg
import structlog

from lumen import audit
from lumen.config import Settings
from lumen.crypto.box import Box
from lumen.jobs import pool
from lumen.net import BlockedAddress
from lumen.plugins.registry import load_plugins, make_pii_screener
from lumen.tools import http_tool, mcp_client
from lumen.tools.registry import LiveTool, allowed_tool

log = structlog.get_logger(__name__)

TIMEOUT_SECONDS = 20.0  # §13 step 3
MAX_RESULT_TOKENS = 6000  # §13 step 3
CHARACTERS_PER_TOKEN = 4  # as `estimate_tokens` in the chat
CUT_NOTE = "\n[The result was cut: it was longer than the limit.]"

NOT_AVAILABLE = "This tool is not available."
CANCELLED = "The person cancelled this tool call. It did not run."

# Calls a tool of one kind: (tool, arguments, decrypted secrets) → the result as text.
Caller = Callable[[LiveTool, dict[str, Any], dict[str, str]], Awaitable[str]]
CALLERS: dict[str, Caller] = {"mcp": mcp_client.call_tool, "http": http_tool.call_tool}


@dataclass(frozen=True)
class LiveOutput:
    """What goes back to the model (to be wrapped in `<tool_result>`), and whether the
    call succeeded."""

    text: str
    ok: bool


async def run_live_tool(
    conn: asyncpg.Connection,
    settings: Settings,
    box: Box,
    name: str,
    arguments: dict[str, Any],
    principals: frozenset[str],
    user_id: uuid.UUID,
    *,
    confirmed: bool | None = None,
) -> LiveOutput:
    """Run the live tool `name` for the person. `confirmed` is True when the person
    allowed the call (None when the tool needs no confirmation)."""
    tool = await allowed_tool(conn, name, principals)
    if tool is None:
        return LiveOutput(NOT_AVAILABLE, ok=False)
    if tool.needs_confirmation and confirmed is not True:  # never without an Allow
        return LiveOutput(CANCELLED, ok=False)
    started = time.monotonic()
    output = await _call(settings, box, tool, arguments)
    await audit.write(
        conn,
        user_id,
        "tool.call",
        target=f"tool:{tool.id}",
        details={
            "tool": tool.name,
            "ok": output.ok,
            "duration_ms": int((time.monotonic() - started) * 1000),
            "confirmed": confirmed,
        },  # never the arguments or the result
    )
    return output


async def run_test_call(
    conn: asyncpg.Connection,
    settings: Settings,
    box: Box,
    tool: LiveTool,
    arguments: dict[str, Any],
    admin_id: uuid.UUID,
) -> tuple[LiveOutput, int]:
    """Run the tool for the portal's test panel (enabled or not, whoever may use it: the
    admin's click is the confirmation); the output and the duration in milliseconds."""
    started = time.monotonic()
    output = await _call(settings, box, tool, arguments)
    duration_ms = int((time.monotonic() - started) * 1000)
    await audit.write(
        conn,
        admin_id,
        "tool.test",
        target=f"tool:{tool.id}",
        details={"tool": tool.name, "ok": output.ok, "duration_ms": duration_ms},
    )  # never the arguments or the result
    return output, duration_ms


async def record_cancel(
    conn: asyncpg.Connection, name: str, principals: frozenset[str], user_id: uuid.UUID
) -> None:
    """Audit a call the person cancelled (or didn't answer); it never ran."""
    tool = await allowed_tool(conn, name, principals)
    await audit.write(
        conn,
        user_id,
        "tool.call",
        target=f"tool:{tool.id}" if tool else None,
        details={"tool": name, "ok": False, "duration_ms": 0, "confirmed": False},
    )


async def _call(
    settings: Settings, box: Box, tool: LiveTool, arguments: dict[str, Any]
) -> LiveOutput:
    caller = CALLERS.get(tool.kind)
    if caller is None:
        return LiveOutput(NOT_AVAILABLE, ok=False)
    if tool.kind == "mcp" and mcp_client.uses_stdio(tool.config) and not settings.tools.allow_stdio:
        log.warning("tool_stdio_off", tool=tool.name)
        return LiveOutput(NOT_AVAILABLE, ok=False)
    try:
        secrets = secrets_of(box, tool)
        raw = await asyncio.wait_for(caller(tool, arguments, secrets), TIMEOUT_SECONDS)
    except TimeoutError:
        log.warning("tool_timed_out", tool=tool.name, seconds=TIMEOUT_SECONDS)
        return LiveOutput("The tool didn't answer in time.", ok=False)
    except BlockedAddress:
        log.warning("tool_address_blocked", tool=tool.name)
        return LiveOutput("The tool's address is on a blocked private network.", ok=False)
    except Exception as error:  # noqa: BLE001 (any failure of the tool goes back to the model)
        log.warning("tool_failed", tool=tool.name, error=type(error).__name__)
        return LiveOutput("The tool failed.", ok=False)
    try:
        text = await pool.run_in_process(
            redact_personal_data,
            cut(str(raw)),
            settings,
            time_limit=settings.jobs.process_timeout_seconds,
        )
    except Exception as error:  # noqa: BLE001 (unscreened results are never used)
        log.warning("tool_result_not_screened", tool=tool.name, error=type(error).__name__)
        return LiveOutput("The tool's result couldn't be checked, so it isn't shown.", ok=False)
    return LiveOutput(text, ok=True)


def cut(text: str) -> str:
    """The text cut to `MAX_RESULT_TOKENS` (about 4 characters per token)."""
    limit = MAX_RESULT_TOKENS * CHARACTERS_PER_TOKEN
    if len(text) <= limit:
        return text
    return text[: limit - len(CUT_NOTE)] + CUT_NOTE


def redact_personal_data(text: str, settings: Settings) -> str:
    """The text with personal data replaced by labels like `[PERSON]` (the `redact`
    policy, §8.4). Runs in the process pool (the screener is CPU-heavy)."""
    load_plugins()
    screener = make_pii_screener(settings)
    return screener.redact(text, screener.screen(text))


def secrets_of(box: Box, tool: LiveTool) -> dict[str, str]:
    """The tool's secrets, decrypted just before the call (never logged)."""
    if not tool.secrets_enc:
        return {}
    values = json.loads(box.decrypt("secrets", tool.secrets_enc).decode("utf-8"))
    return {str(key): str(value) for key, value in values.items()}
