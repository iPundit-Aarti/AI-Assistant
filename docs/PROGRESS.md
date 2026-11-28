# Progress

Updated by the developer (or agent) at the end of every task. Newest entries at the top of each section.

## In progress

| Task | Who | Started | Notes |
|---|---|---|---|
| 0.3 License check and notices | Claude (agent) | 2026-11-28 | Branch `chore/task-0.3`. Passing locally; waiting for the psycopg check in CI. |

## Done

| Task | Date | Summary | Deviations / ADR | Clean-room note (permission tasks only) |
|---|---|---|---|---|
| 0.2 CI pipeline | 2026-11-28 | GitHub Actions (`.github/workflows/ci.yml`) on Ubuntu and Windows: ruff format/check, mypy, pytest (Postgres 16 + pgvector service on Ubuntu, `LUMEN_TEST_DATABASE_URL` set there), Prettier, ESLint, Vitest, frontend build, gitleaks over full history; Hugging Face model cache. Added ESLint config and a placeholder Vitest test per frontend package. Check passed on PR #1: failing test → required checks red and "Merging is blocked" (ruleset `protect-main`); after removing it, all 5 checks green. | TypeScript pinned to 6.0 (typescript-eslint does not support TS 7.0 yet). `setup-uv` pinned to a full tag (`v10.4.0`), since it has no floating major tag. gitleaks runs from its MIT release binary (checksum-verified), not gitleaks-action, which needs a license key for organization repos. Model cache key hashes `scripts/model_licenses.yaml` (arrives in task 0.3). | — |
| 0.1 Create the repository | 2026-11-28 | DESIGN §4 layout with empty packages; `backend/pyproject.toml` (Python 3.12, uv, ruff, mypy strict, pytest, pytest-asyncio) with a placeholder test; `frontend/` pnpm workspace (`app`, `widget`, `shared`: Vite 8, React 19, TypeScript strict, Tailwind v4); `.editorconfig`, `.gitattributes`, `.gitignore`, pre-commit (ruff, prettier); `.github/CODEOWNERS`. | CODEOWNERS names `@manoj-ipundit` as the senior engineer. Migrations owner path is `backend/migrations/` (where DESIGN §4 puts Alembic). `widget` is a plain Vite page for now; the `<lumen-chat>` custom element comes in phase 7. TypeScript resolved to 7.0. | — |

## Blocked

| Task | Question | Options considered | Asked whom / when |
|---|---|---|---|
| — | | | |

## Measurements

Record spike results, quality scores and performance numbers here (or link to `docs/adr/` and `docs/perf/`).
