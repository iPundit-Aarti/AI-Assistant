"""A small MCP server with fake CAD data (task 8.2, DESIGN §13), for tests and demos.

Tools: `search_parts(query)`, `get_assembly(id)`, `get_revisions(id)`. Nothing here is
real: the parts, assemblies and revisions are made up.

Run it with the Python of Lumen's backend (it needs the `mcp` package):

    uv run --project backend python examples/mcp-cad-mock/server.py            # stdio
    uv run --project backend python examples/mcp-cad-mock/server.py --http     # http://127.0.0.1:8700/mcp
"""

from __future__ import annotations

import argparse
from typing import Any

from mcp.server.mcpserver import MCPServer

PARTS: dict[str, dict[str, Any]] = {
    "P-100": {"id": "P-100", "name": "Mounting bracket", "material": "Steel S235"},
    "P-101": {"id": "P-101", "name": "Hex bolt M8x30", "material": "Steel 8.8"},
    "P-102": {"id": "P-102", "name": "Base plate", "material": "Aluminium 6061"},
    "P-200": {"id": "P-200", "name": "Drive shaft", "material": "Steel 42CrMo4"},
    "P-201": {"id": "P-201", "name": "Ball bearing 6204", "material": "Bearing steel"},
}

ASSEMBLIES: dict[str, dict[str, Any]] = {
    "A-1042": {
        "id": "A-1042",
        "name": "Motor mount",
        "parts": ["P-100", "P-101", "P-102"],
        "latest_revision": "C",
    },
    "A-2001": {
        "id": "A-2001",
        "name": "Drive unit",
        "parts": ["P-200", "P-201"],
        "latest_revision": "A",
    },
}

REVISIONS: dict[str, list[dict[str, Any]]] = {
    "A-1042": [
        {"revision": "A", "date": "2026-03-02", "changes": ["First release."]},
        {
            "revision": "B",
            "date": "2026-07-15",
            "changes": ["Base plate P-102 changed from steel to aluminium 6061."],
        },
        {
            "revision": "C",
            "date": "2026-11-30",
            "changes": [
                "Bracket P-100 thickness changed from 4 mm to 5 mm.",
                "Bolts changed from M6 to M8 (P-101).",
            ],
        },
    ],
    "A-2001": [{"revision": "A", "date": "2026-05-20", "changes": ["First release."]}],
}

server = MCPServer("cad-mock", instructions="Fake CAD data for Lumen's tests and demos.")


@server.tool()
def search_parts(query: str) -> list[dict[str, Any]]:
    """Find parts whose ID, name or material contains the query (fake data)."""
    words = query.lower().split()
    return [
        part
        for part in PARTS.values()
        if all(word in " ".join(part.values()).lower() for word in words)
    ]


@server.tool()
def get_assembly(id: str) -> dict[str, Any]:  # noqa: A002 (the tool's parameter name)
    """An assembly with its parts and latest revision (fake data)."""
    assembly = ASSEMBLIES.get(id.strip().upper())
    if assembly is None:
        raise ValueError(f"No assembly {id!r}.")
    return {**assembly, "parts": [PARTS[part] for part in assembly["parts"]]}


@server.tool()
def get_revisions(id: str) -> list[dict[str, Any]]:  # noqa: A002 (the tool's parameter name)
    """An assembly's revisions, oldest first, with what changed in each (fake data)."""
    revisions = REVISIONS.get(id.strip().upper())
    if revisions is None:
        raise ValueError(f"No assembly {id!r}.")
    return revisions


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--http", action="store_true", help="streamable HTTP instead of stdio")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8700)
    options = parser.parse_args()
    if options.http:
        server.run("streamable-http", host=options.host, port=options.port)
    else:
        server.run()


if __name__ == "__main__":
    main()
