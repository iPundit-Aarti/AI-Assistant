# Progress

Updated by the developer (or agent) at the end of every task. Newest entries at the top of each section.

## In progress

| Task | Who | Started | Notes |
|---|---|---|---|
| 0.2 CI pipeline | Claude (agent) | 2026-11-28 | Workflow written and passing locally; waiting for the pull-request check on GitHub. |

## Done

| Task | Date | Summary | Deviations / ADR | Clean-room note (permission tasks only) |
|---|---|---|---|---|
| 0.1 Create the repository | 2026-11-28 | DESIGN §4 layout with empty packages; `backend/pyproject.toml` (Python 3.12, uv, ruff, mypy strict, pytest, pytest-asyncio) with a placeholder test; `frontend/` pnpm workspace (`app`, `widget`, `shared`: Vite 8, React 19, TypeScript strict, Tailwind v4); `.editorconfig`, `.gitattributes`, `.gitignore`, pre-commit (ruff, prettier); `.github/CODEOWNERS`. | CODEOWNERS names `@manoj-ipundit` as the senior engineer. Migrations owner path is `backend/migrations/` (where DESIGN §4 puts Alembic). `widget` is a plain Vite page for now; the `<lumen-chat>` custom element comes in phase 7. TypeScript resolved to 7.0. | — |

## Blocked

| Task | Question | Options considered | Asked whom / when |
|---|---|---|---|
| — | | | |

## Measurements

Record spike results, quality scores and performance numbers here (or link to `docs/adr/` and `docs/perf/`).
