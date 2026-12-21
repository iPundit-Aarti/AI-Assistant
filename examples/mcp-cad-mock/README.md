# CAD mock (MCP server)

A small MCP server with **fake** CAD data, used in Lumen's tests and demos (task 8.2,
DESIGN §13). Tools:

| Tool | Does |
|---|---|
| `search_parts(query)` | Parts whose ID, name or material contains the words |
| `get_assembly(id)` | An assembly (`A-1042`, `A-2001`) with its parts and latest revision |
| `get_revisions(id)` | An assembly's revisions, oldest first, with what changed |

## Run

From the repository root, with the backend's Python (it has the `mcp` package):

```bash
uv run --project backend python examples/mcp-cad-mock/server.py --http   # http://127.0.0.1:8700/mcp
```

Without `--http` it talks over stdin/stdout (stdio). Lumen starts stdio servers itself,
and only when `tools.allow_stdio: true` is set in its config file (local runs).

## Connect it to Lumen

1. List its tools: `POST /api/admin/tools/mcp/tools` with `{"url": "http://127.0.0.1:8700/mcp"}`.
2. Register the ones to use: `POST /api/admin/tools` with `kind: "mcp"`, a `name`, a
   `description`, and `config: {"url": "http://127.0.0.1:8700/mcp", "tool": "get_revisions",
   "parameters": <the tool's parameters from step 1>}`.
3. Check it: `POST /api/admin/tools/{id}/check`.

Then ask in the chat: "What changed in the latest revision of assembly A-1042?"
