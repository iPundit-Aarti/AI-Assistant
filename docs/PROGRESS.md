# Progress

Updated by the developer (or agent) at the end of every task. Newest entries at the top of each section.

## In progress

| Task | Who | Started | Notes |
|---|---|---|---|
| — | | | |

## Done

| Task | Date | Summary | Deviations / ADR | Clean-room note (permission tasks only) |
|---|---|---|---|---|
| 0.3 License check and notices | 2026-11-28 | `scripts/license_policy.yaml` (02 §1 allow-list, not-allowed packages from 02 §3.1, aliases, reviewed exceptions), `scripts/check_licenses.py` (pip-licenses + license-checker-rseidelsohn; fails on not-allowed or unknown licenses, naming each package; `--list` prints all), `scripts/make_notices.py` → `THIRD_PARTY_NOTICES.md` (shipped packages, `_vendor/` licenses, shipped models), `scripts/model_licenses.yaml` (15 models, licenses checked against the official model cards). CI job `license check`, added to the `protect-main` required checks. Check passed: psycopg on PR #3 → license check red, merge blocked; removed → green. | Developer decision (option 1): BlueOak-1.0.0 added to the allow-list; CC-BY-4.0 `caniuse-lite` and CC-BY-3.0 `spdx-exceptions`/`spdx-ranges` allowed as dev/build-only exceptions (fail if they ever ship). Dual licenses with a non-allowed option fail ("ask first"). Notices list only production dependencies. Scripts work from the repo root (`uv run --project backend …`) or from `backend/`. MiniLM reranker is now `cross-encoder/ms-marco-MiniLM-L6-v2` on Hugging Face (old name redirects). **For 0.4:** the `docling-project/docling-models` card lists Apache-2.0 and CDLA-Permissive-2.0; confirm before it ships. | — |
| 0.2 CI pipeline | 2026-11-28 | GitHub Actions (`.github/workflows/ci.yml`) on Ubuntu and Windows: ruff format/check, mypy, pytest (Postgres 16 + pgvector service on Ubuntu, `LUMEN_TEST_DATABASE_URL` set there), Prettier, ESLint, Vitest, frontend build, gitleaks over full history; Hugging Face model cache. Added ESLint config and a placeholder Vitest test per frontend package. Check passed on PR #1: failing test → required checks red and "Merging is blocked" (ruleset `protect-main`); after removing it, all 5 checks green. | TypeScript pinned to 6.0 (typescript-eslint does not support TS 7.0 yet). `setup-uv` pinned to a full tag (`v10.4.0`), since it has no floating major tag. gitleaks runs from its MIT release binary (checksum-verified), not gitleaks-action, which needs a license key for organization repos. Model cache key hashes `scripts/model_licenses.yaml` (arrives in task 0.3). | — |
| 0.1 Create the repository | 2026-11-28 | DESIGN §4 layout with empty packages; `backend/pyproject.toml` (Python 3.12, uv, ruff, mypy strict, pytest, pytest-asyncio) with a placeholder test; `frontend/` pnpm workspace (`app`, `widget`, `shared`: Vite 8, React 19, TypeScript strict, Tailwind v4); `.editorconfig`, `.gitattributes`, `.gitignore`, pre-commit (ruff, prettier); `.github/CODEOWNERS`. | CODEOWNERS names `@manoj-ipundit` as the senior engineer. Migrations owner path is `backend/migrations/` (where DESIGN §4 puts Alembic). `widget` is a plain Vite page for now; the `<lumen-chat>` custom element comes in phase 7. TypeScript resolved to 7.0. | — |

## Blocked

| Task | Question | Options considered | Asked whom / when |
|---|---|---|---|
| — | | | |

## Measurements

Record spike results, quality scores and performance numbers here (or link to `docs/adr/` and `docs/perf/`).
