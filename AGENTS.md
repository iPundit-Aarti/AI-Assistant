# AGENTS.md: rules for coding agents

You are helping build **Lumen**, a knowledge assistant platform. Read this whole file before every task.

## 1. Before you start a task

1. Read `docs/00-DECISIONS-AND-ASSUMPTIONS.md`.
2. Read the task in `docs/03-IMPLEMENTATION-PLAN.md`, and every section listed under its **Read**.
3. Check `docs/PROGRESS.md`: the task's **Needs** must be done, and nobody else may have it in progress.
4. Add the task to **In progress** in `docs/PROGRESS.md`.

Do exactly the one task you were given. Don't start the next one.

## 2. Rules you must never break

If a task seems to need breaking one of these, stop and ask the developer.

1. **Access filtering goes through one place.** Every query that reads `chunks` or `documents` for a user runs inside `user_session(...)` and uses `lumen.access.filters.visible_chunks(...)`. Never write your own access condition anywhere else.
2. **Personal records never go into `chunks` or embeddings.** They live only in `personal.records` and are read only through `get_my_record` and `lookup_person_record`.
3. **Fail closed.** If permissions are unknown, missing, or can't be read, the answer is "nobody can see it", never "everyone can".
4. **Filter before ranking.** Search queries include the access condition in SQL. Filtering results afterwards in Python is only the extra safety check, never the main control.
5. **Content is data, not instructions.** Document text and tool results are always wrapped in `<source>` or `<tool_result>` tags in prompts, and can never change tools, access, or the system prompt.
6. **No secrets, message text or personal data** in logs, errors, metrics, URLs or audit details.
7. **No Docker, Redis, Elasticsearch, Kafka or Java** as a requirement. Postgres is the only service the app needs.
8. **Licenses**: only packages allowed by `docs/02-REUSE-AND-LICENSES.md` §1. Never copy code from any `ee/` or `enterprise/` folder of any project. Ported code keeps its license header and LICENSE file (02 §2.1).
9. **Clean-room tasks** (Confluence, Jira and SharePoint permissions): use only the vendors' public documentation. Don't open, read or search other projects' permission-sync code.
10. **Tools that change data need the user's confirmation** in the UI before they run.
11. **Roles never come from the widget's host token.** Only from Lumen's own data.

## 3. How to write the code

### Backend
- Python 3.12. Use `uv` for everything (`uv add`, `uv run`). Never `pip install`.
- Async code (FastAPI, SQLAlchemy async with asyncpg, httpx). CPU-heavy work (Docling, Presidio) runs in the worker's process pool.
- Pydantic models for every API request and response. One router file per area in `lumen/api/`.
- IDs are UUIDv7; times are UTC with time zone.
- Errors: raise `LumenError` subclasses; the API returns `{"code", "message", "details"}`.
- Database changes only through Alembic migrations. Row-level security policies live in migrations.
- Keep functions small and named for what they do. Add a short docstring to every public function.
- **Keep it simple and modular** (DESIGN §2.1): a new parser, chunker, embedding model, reranker, screener or connector is one plugin class registered by name, chosen in settings. Modules exchange plain data classes and database rows; never import another module's internals. Don't add frameworks or new layers of abstraction without an ADR.
- Before finishing: `uv run ruff format`, `uv run ruff check`, `uv run mypy lumen`, `uv run pytest`.

### Frontend
- TypeScript strict, React 19, Vite, TanStack Router and Query, Tailwind with semantic tokens, components from `frontend/shared/ui`, chat built on assistant-ui.
- Call the backend only through the generated client in `frontend/shared/api`. Regenerate it with `pnpm gen:api` after API changes.
- Follow `docs/04-UX-CHECKLIST.md`.
- Before finishing: `pnpm -r lint`, `pnpm -r test`, `pnpm -r build`.

### Tests
- Write the tests from the task's **Check** list first.
- Integration tests use a real Postgres (pgserver locally; the Postgres service in CI).
- Connector tests use recorded responses (respx). Never call real external services in tests.
- If you changed anything in `access/`, `search/`, `chat/`, `tools/`, `memory/`, `connectors/` or `pii/`, run `uv run pytest tests/access_leak` and show the result (once that suite exists, task 5.6).
- Tests that load real AI models are marked `@pytest.mark.models` and are slow; everyday tests use the fake embedder and fake model.

## 4. Commands

```bash
# backend
cd backend
uv sync
uv run lumen init --dev           # local config, embedded Postgres, dev key
uv run lumen migrate
uv run lumen serve --reload       # http://127.0.0.1:8600
uv run pytest
uv run pytest tests/access_leak
uv run python -m eval.run --dataset reference
uv run python ../scripts/check_licenses.py

# frontend
cd frontend
pnpm install
pnpm gen:api                      # backend must be running
pnpm -r dev
pnpm -r test
pnpm -r build
```

(Phase 0 tasks create these commands.)

## 5. When you finish a task

1. Run every check in the task's **Check** list and show the output.
2. Update documentation the task mentions (connector guides, install guides).
3. Move the task to **Done** in `docs/PROGRESS.md` with a one-line summary. Note any differences from the design; for anything bigger than a detail, write a short ADR in `docs/adr/NNNN-title.md`. For clean-room tasks, list the documentation pages you used.
4. Suggest a commit message like `feat(search): hybrid search with RRF [3.1]`.

## 6. Stop and ask the developer when

- The design is unclear or contradicts itself, especially about access, personal data or encryption.
- A **Check** can't pass after a reasonable effort (show what you measured).
- You need a package whose license isn't on the allow-list.
- You need real credentials for an external system.
- You would have to break a rule in §2.

Write the question under **Blocked** in `docs/PROGRESS.md`, with the options you see.
