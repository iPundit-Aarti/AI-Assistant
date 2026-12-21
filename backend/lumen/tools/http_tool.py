"""HTTP APIs as live tools (task 8.3, DESIGN §13).

A tool row of kind `http` is one request to one API. Its `config`:

- `method`: GET, POST, PUT, PATCH or DELETE (default GET);
- `url`: a URL template, `https://plm.example.com/api/parts/{id}`. Each `{name}` is
  filled with the argument of that name, URL-encoded. Placeholders may only stand in the
  path or the query, never in the scheme or the host (the model can't choose where the
  request goes);
- `parameters`: the JSON schema of the arguments (every placeholder must be one of its
  properties);
- `headers`: plain headers sent with every call (`{"Accept": "application/json"}`);
- `allow_private_network`: call a private, loopback or link-local address (default
  off, DESIGN §19.1; on only for a trusted intranet API).

Arguments not used in the URL go as query parameters (GET, DELETE) or as the JSON body
(POST, PUT, PATCH). Secrets go as HTTP headers (`{"Authorization": "Bearer …"}`), like
MCP. Redirects are not followed, at most `MAX_RESPONSE_BYTES` of the answer are read, and
an answer other than 2xx is a failure (its text isn't passed on).
"""

from __future__ import annotations

import json
import re
from typing import Any
from urllib.parse import quote

import httpx

from lumen.net import BlockedAddress, check_public_url
from lumen.tools.registry import LiveTool

METHODS = ("GET", "POST", "PUT", "PATCH", "DELETE")
QUERY_METHODS = {"GET", "DELETE"}  # the other arguments go in the query, else in the body
KEYS = {"method", "url", "parameters", "headers", "allow_private_network"}
PLACEHOLDER = re.compile(r"\{([A-Za-z_][A-Za-z0-9_]*)\}")
HEADER_NAME = re.compile(r"^[A-Za-z0-9!#$%&'*+.^_`|~-]{1,100}$")
FIXED_HEADERS = {"host", "content-length", "transfer-encoding", "connection"}
MAX_HEADERS = 20
MAX_URL = 2000
MAX_RESPONSE_BYTES = 1_000_000  # more than the 6,000-token cut needs
TIMEOUT_SECONDS = 20.0  # §13 step 3 (live.py also limits the whole call)


class ToolFailed(Exception):
    """The API answered with an error or a redirect (its text isn't passed on)."""


def placeholders(url: str) -> list[str]:
    """The `{name}` placeholders in a URL template, in order."""
    return PLACEHOLDER.findall(url)


def _authority(url: str) -> str:
    """The scheme and host part of a URL (up to the path, query or fragment)."""
    scheme, _, rest = url.partition("://")
    return scheme + "://" + re.split(r"[/?#]", rest, maxsplit=1)[0]


def check_config(config: dict[str, Any]) -> None:
    """Raise ValueError if the HTTP tool's settings are wrong (see the module docstring)."""
    unknown = sorted(set(config) - KEYS)
    if unknown:
        raise ValueError(f"unknown setting {unknown[0]!r}")
    method = config.get("method", "GET")
    if method not in METHODS:
        raise ValueError(f'"method" must be one of {", ".join(METHODS)}')
    url = config.get("url")
    if not isinstance(url, str) or not url.startswith(("http://", "https://")):
        raise ValueError('"url" must start with http:// or https://')
    if len(url) > MAX_URL:
        raise ValueError(f'"url" is too long (at most {MAX_URL} characters)')
    if "{" in _authority(url) or "}" in _authority(url):
        raise ValueError("placeholders may only be in the path or the query, not the host")
    if "{" in PLACEHOLDER.sub("", url) or "}" in PLACEHOLDER.sub("", url):
        raise ValueError('placeholders look like {name}: letters, digits and "_"')
    schema = config.get("parameters") or {}
    properties = schema.get("properties") if isinstance(schema, dict) else None
    names = set(properties) if isinstance(properties, dict) else set()
    for name in placeholders(url):
        if name not in names:
            raise ValueError(f"the placeholder {{{name}}} is not one of the parameters")
    headers = config.get("headers", {})
    if not isinstance(headers, dict) or len(headers) > MAX_HEADERS:
        raise ValueError(f'"headers" must be at most {MAX_HEADERS} name: value pairs')
    for name, value in headers.items():
        _check_header(name, value)
    if not isinstance(config.get("allow_private_network", False), bool):
        raise ValueError('"allow_private_network" must be true or false')


def check_secrets(secrets: dict[str, str]) -> None:
    """Raise ValueError if a secret can't be sent as a header."""
    for name, value in secrets.items():
        _check_header(name, value)


def _check_header(name: Any, value: Any) -> None:
    if not isinstance(name, str) or not HEADER_NAME.match(name):
        raise ValueError("a header name may only hold letters, digits and - _ .")
    if name.lower() in FIXED_HEADERS:
        raise ValueError(f"the {name} header is set by Lumen")
    if not isinstance(value, str) or "\n" in value or "\r" in value:
        raise ValueError(f"the {name} header must be one line of text")


def _text(value: Any) -> str:
    """An argument as text: true/false for booleans, JSON for lists and objects."""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, str | int | float):
        return str(value)
    return json.dumps(value, ensure_ascii=False)


def build_request(
    config: dict[str, Any], arguments: dict[str, Any]
) -> tuple[str, str, dict[str, str], dict[str, Any] | None]:
    """The request for these arguments: method, URL, query parameters and JSON body.
    ValueError if an argument the URL needs is missing."""
    method = config.get("method", "GET")
    url = config["url"]
    used = placeholders(url)
    for name in used:
        if arguments.get(name) is None:
            raise ValueError(f"the argument {name!r} is missing")
    url = PLACEHOLDER.sub(lambda match: quote(_text(arguments[match[1]]), safe=""), url)
    rest = {key: value for key, value in arguments.items() if key not in used}
    if method in QUERY_METHODS:
        query = {key: _text(value) for key, value in rest.items() if value is not None}
        return method, url, query, None
    return method, url, {}, rest or None


async def call_tool(tool: LiveTool, arguments: dict[str, Any], secrets: dict[str, str]) -> str:
    """Send the tool's request and return the answer as text. Raises ToolFailed for an
    answer other than 2xx, `BlockedAddress` for a private address that isn't allowed."""
    method, url, query, body = build_request(tool.config, arguments)
    await check_public_url(
        url, allow_private_network=tool.config.get("allow_private_network") is True
    )
    headers = {"User-Agent": "Lumen", **tool.config.get("headers", {}), **secrets}
    async with (
        httpx.AsyncClient(timeout=TIMEOUT_SECONDS, follow_redirects=False) as client,
        client.stream(method, url, params=query, json=body, headers=headers) as response,
    ):
        if not response.is_success:
            raise ToolFailed(f"status {response.status_code}")
        content = b""
        async for chunk in response.aiter_bytes():
            content += chunk
            if len(content) >= MAX_RESPONSE_BYTES:
                content = content[:MAX_RESPONSE_BYTES]
                break
    text = content.decode(response.encoding or "utf-8", errors="replace").strip()
    return text or "The tool returned nothing."


async def check_tool(tool: LiveTool) -> str | None:
    """The health check without sending a request (a call may change data): the settings
    are right and the address may be called. None when fine, else what is wrong."""
    try:
        check_config(tool.config)
    except ValueError as error:
        return f"The settings are wrong: {error}."
    try:
        await check_public_url(
            tool.config["url"],
            allow_private_network=tool.config.get("allow_private_network") is True,
        )
    except BlockedAddress as error:
        return f"The address can't be called: {error}."
    return None
