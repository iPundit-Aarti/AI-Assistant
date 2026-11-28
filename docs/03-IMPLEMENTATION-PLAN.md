# 03: Implementation plan

A step-by-step plan that a junior developer can follow with a coding agent, from an empty folder to a released product.

**Build order (decision C10): ingestion first, then connectors, then people and access, then chat.** Each phase ends with something that works and can be shown, so the product grows in small, usable steps.

## How to work through this plan

1. Do the tasks **in order**. Each task lists what it depends on (**Needs**).
2. For each task, give your coding agent the **standard prompt** below, filling in the task number.
3. When the agent says it's done, **you** run the **Check** steps yourself. Don't skip this: it's how you catch mistakes.
4. Open a pull request. Tasks marked 🔒 touch security-critical code and need review by the senior engineer before merging.
5. Confirm the agent updated `docs/PROGRESS.md`.

### Standard agent prompt

```
Read AGENTS.md, then docs/00-DECISIONS-AND-ASSUMPTIONS.md, then the sections of
docs/01-DESIGN.md and docs/02-REUSE-AND-LICENSES.md that task <N> lists under "Read".
Implement task <N> from docs/03-IMPLEMENTATION-PLAN.md exactly. Keep it simple:
small modules, plain data classes, no new abstractions unless the task asks for them.
Write the tests listed under "Check" first, then the code.
Run all checks listed for the task and show me the output.
Update docs/PROGRESS.md. Don't start the next task.
If anything in the design is unclear or contradicts itself, stop and ask me.
```

For tasks marked **clean-room**, add: `Do not open, read or search any file under an "ee" or "enterprise" folder of any other project.`

### Effort and timeline

Estimates assume one senior engineer reviewing and two or three junior developers with coding agents (assumption A1). "Days" are working days for one developer.

| Phase | Name | Days | Can start after |
|---|---|---|---|
| 0 | Project set-up and model spike | 7 | — |
| 1 | Ingestion core (command line) | 14 | 0 |
| 2 | Ingestion portal, first VM install, offline bundle | 21 | 1 |
| 3 | Connectors (content) | 16 | 1 (portal pages need 2) |
| 4 | People, access and source permissions | 18 | 2, 3 |
| 5 | Search and chat backend | 12 | 4 |
| 6 | Chat screen and remaining portal pages | 8 | 5 |
| 7 | Widget | 6 | 6 |
| 8 | Live tools (MCP) | 6 | 5 |
| 9 | Memory and consent | 5 | 6 |
| 10 | Human handover | 10 | 6 |
| 11 | Security, encryption, hardened VM install, release bundles | 12 | 7–10 |
| 12 | Quality, polish, release | 8 | 11 |
| | **Total** | **~143 developer-days** | about **4.5–5 months** with 3 developers in parallel, plus 2–3 weeks of buffer |

Phases 3 (connectors) can run in parallel with phase 2 (portal) once phase 1 is done: one developer on connectors, one on the portal.

**Milestones** (each has a demo script in `docs/demos/`):
- **M1** (after phase 1): `lumen ingest ./folder` indexes a folder; `lumen search "question"` returns the right passages.
- **M2** (after phase 2): an admin uploads documents in the portal, sets folder roles, reviews documents held for personal data, and sees progress, on a laptop **and** on a VM installed from the offline bundle with networking blocked.
- **M3** (after phase 3): file share, website, SQL, Confluence, Jira and SharePoint content indexed from the portal.
- **M4** (after phase 5): employees sign in and get cited answers that respect their roles and source permissions.
- **M5** (after phase 11): installed on a VM with HTTPS, encryption and backups.
- **v1.0** (after phase 12).

---

## Phase 0: Project set-up and model spike

### 0.1 Create the repository
- **Read**: DESIGN §2.1, §3, §4. AGENTS.md.
- **Build**: The folder layout of DESIGN §4 with empty packages. `backend/pyproject.toml` (Python 3.12, uv, ruff, mypy, pytest, pytest-asyncio). `frontend/` pnpm workspace with `app`, `widget`, `shared` (Vite + React 19 + TypeScript strict + Tailwind v4). `docs/PROGRESS.md`. `.editorconfig`, `.gitignore`, pre-commit (ruff, prettier). `CODEOWNERS` listing the senior engineer for `backend/lumen/access/`, `search/`, `pii/`, `crypto/`, `auth/`, `migrations/`.
- **Check**: `cd backend && uv sync && uv run pytest` passes (one placeholder test). `cd frontend && pnpm install && pnpm -r build` passes.
- **Needs**: —

### 0.2 CI pipeline
- **Read**: DESIGN §23.
- **Build**: CI workflow (GitHub Actions or the team's CI) on Ubuntu and Windows: ruff, mypy, pytest (with a Postgres 16 + pgvector service on Ubuntu), eslint, prettier, vitest, frontend build, secret scanning (gitleaks). Cache the downloaded model files between runs.
- **Check**: A pull request with a failing test is blocked; after fixing it, CI is green.
- **Needs**: 0.1

### 0.3 License check and notices
- **Read**: 02-REUSE-AND-LICENSES §1, §3, §4.
- **Build**: `scripts/license_policy.yaml`, `scripts/check_licenses.py`, `scripts/make_notices.py`, `scripts/model_licenses.yaml` (with the model card URLs from 02 §3.4). Add the license check to CI.
- **Check**: Temporarily add `psycopg` → CI fails naming it. Remove it → passes. `uv run python scripts/make_notices.py` produces `THIRD_PARTY_NOTICES.md`.
- **Needs**: 0.2

### 0.4 Spike: local run and model choice
- **Read**: DESIGN §8.6, §10.3, §12.1, §21.1, §24.
- **Build**: `deploy/local/spike/` with small scripts that:
  1. start pgserver, enable pgvector, create a `halfvec(1024)` HNSW index, insert 200k random vectors with random `access` arrays, and time the filtered query from DESIGN §10.2;
  2. parse three sample files (40-page PDF with tables, scanned PDF, DOCX) with Docling;
  3. run Presidio on the text;
  4. **embedding bake-off**: embed 300 sample company-style documents and 60 questions (write them in `eval/datasets/spike/`) with `microsoft/harrier-oss-v1-0.6b`, `Qwen/Qwen3-Embedding-0.6B` and `BAAI/bge-m3` through sentence-transformers (with the correct query instructions), and report: right document in top 5 and top 10, chunks per second on CPU, memory used;
  5. **reranker bake-off**: rerank the top 20 for each question with `BAAI/bge-reranker-v2-m3`, `cross-encoder/ms-marco-MiniLM-L-6-v2` and `Qwen/Qwen3-Reranker-0.6B`, and report the improvement in top-5 accuracy and the time per question;
  6. **size profiles**: run steps 2–5 on a 4 vCPU / 16 GB Linux VM and record peak memory with 2 parsing processes (DESIGN §21.4);
  7. **embedded Postgres as a service**: run pgserver's Postgres under systemd on that VM for a day of repeated restarts and `pg_dump` backups, to decide whether the `small` profile may use it (DESIGN §21.3).
- **Check**: Runs on Windows 11, macOS and Ubuntu. Results in `docs/adr/0001-local-run-and-models.md`, ending with decisions: the default embedding model and reranker (set them in `lumen.yaml` defaults), the `small` profile settings, and whether embedded Postgres is allowed for `small`. If pgserver fails anywhere, document the fallback (a normal Postgres + pgvector install).
- **Needs**: 0.1

### 0.5 Settings, logging and the `lumen` command
- **Read**: DESIGN §20 (logs), §22.
- **Build**: `lumen/config.py` (pydantic-settings: YAML + `LUMEN_` environment variables). structlog JSON logging with a redaction processor (keys like `password`, `secret`, `token`, `api_key`, `authorization`, `content`, and values that look like keys). Typer CLI with `init`, `serve`, `worker`, `migrate`, `doctor`, `ingest`, `search`, `keys`, `backup`, `restore`, `create-admin` (empty bodies are fine for now).
- **Check**: `uv run lumen --help` lists the commands. A unit test logs `{"api_key": "sk-123", "message": "hi"}` and the output contains neither `sk-123` nor the raw value.
- **Needs**: 0.1

### 0.6 `lumen init`, `lumen serve`, `lumen doctor`
- **Read**: DESIGN §2, §21.1.
- **Build**: `init --profile small|standard` (default `small`) creates `~/.lumen/` (config with the profile's defaults from DESIGN §21.4, files folder, models folder, embedded Postgres data folder), stores a master key in the OS key store (falls back to a key file with a loud warning), downloads the default models (or uses `--models-from <folder>`, which the offline bundle relies on), and prints next steps. `serve` starts the FastAPI app (`/healthz`, `/readyz`) and the worker loop in one process. `doctor` runs the checks in DESIGN §21.1 with a fix hint for each failure.
- **Check**: On a clean laptop: `lumen init`, `lumen serve`, then `http://127.0.0.1:8600/healthz` → `{"status":"ok"}` within 15 s. `lumen doctor` shows all checks.
- **Needs**: 0.4, 0.5

---

## Phase 1: Ingestion core (command line)

Everything in this phase is usable from the command line, with no web UI and no sign-in yet. Documents get the connector's default access (`everyone`) or folder rules; full access control arrives in phase 4.

### 1.1 Core database schema 🔒
- **Read**: DESIGN §5.1 (`users`, `settings`), §5.2, §5.5 (`audit_log`), §5.6, §7.
- **Build**: SQLAlchemy models and Alembic migrations for: `users`, `settings`, `connectors`, `access_rules`, `documents`, `chunks`, `jobs`, `schedules`, `audit_log`. Database roles `lumen_migrator`, `lumen_app`, `lumen_worker`, `lumen_admin` with grants (§5.6). `lumen migrate`; `lumen init` runs migrations. (Other tables come with the phases that need them.)
- **Check**: `uv run lumen migrate` then `uv run lumen migrate --down base` both work. A test as `lumen_app` tries `DELETE FROM audit_log` → permission error.
- **Needs**: 0.6

### 1.2 Job queue and scheduler
- **Read**: DESIGN §7. 02-REUSE §2 (Procrastinate ideas).
- **Build**: `lumen/jobs/`: `enqueue(kind, payload, priority, unique_key)`, worker loop (`LISTEN` + 2 s poll), handler registry (`@job("process_document")`), retries with backoff, stale-lock recovery, scheduler with an advisory lock and croniter, clean-up of old jobs, a process pool for CPU-heavy work. `lumen worker` runs only the worker; `lumen serve` runs both.
- **Check**: 1,000 jobs with 4 workers → each runs exactly once; a job failing twice then succeeding ends `done` with attempts = 3; a job always failing ends `failed` after 5; a killed worker's job runs again after the lock timeout (short timeout in the test); a duplicate `unique_key` while queued → one job.
- **Needs**: 1.1

### 1.3 File storage and basic encryption 🔒
- **Read**: DESIGN §19.3.
- **Build**: `lumen/storage.py` (save, open, delete under `storage.files_path`, random names in date folders, path traversal protection). `lumen/crypto/box.py`: AES-256-GCM `encrypt(purpose, bytes)` / `decrypt(purpose, bytes)` with one data key per purpose wrapped by the master key from the OS key store or key file. All secrets (connector credentials) go through it from now on. Key providers and rotation come in 11.1.
- **Check**: Save/read/delete tests; `../../etc/passwd` is rejected; encrypt→decrypt round trip; tampered ciphertext → error; missing master key → the app refuses to start with a clear message.
- **Needs**: 0.6

### 1.4 Plugin registry and interfaces
- **Read**: DESIGN §2.1.
- **Build**: `lumen/plugins/registry.py` (registries, decorators, loading entry points) and `lumen/plugins/types.py` with the interfaces and data classes `Block`, `Chunk`, `Findings`: `Extractor`, `Chunker`, `Embedder`, `Reranker`, `PiiScreener`. `lumen doctor` lists registered plugins.
- **Check**: A test registers a dummy embedder from a test entry point and selects it by name through settings. An unknown name in settings gives a clear start-up error listing the available names.
- **Needs**: 0.5

### 1.5 Text extraction
- **Read**: DESIGN §8.3. 02-REUSE §3.1 (allowed Docling extras).
- **Build**: `plugins/extractors/docling.py` (allowed extras only, output as `Block`s, time limit, OCR for pages without text) and `plugins/extractors/plain.py` (fallback: pypdfium2, python-docx, openpyxl, python-pptx, plain text).
- **Check**: Snapshot tests on `backend/tests/fixtures/docs/` (PDF with a table, scanned PDF, DOCX with headings, PPTX, XLSX, HTML, Markdown, PNG with text). A file that makes Docling fail falls back to plain extraction. The license check still passes.
- **Needs**: 1.4

### 1.6 Chunking
- **Read**: DESIGN §8.5. 02-REUSE §2 (RAGFlow ideas).
- **Build**: `plugins/chunkers/structured.py`.
- **Check**: Property tests: no chunk above 800 tokens; all document text is covered; no chunk crosses a top-level heading; table headers repeat on split tables. Snapshot tests on the fixtures.
- **Needs**: 1.5

### 1.7 Embedders
- **Read**: DESIGN §8.6, §12.1. The spike decision in `docs/adr/0001-local-run-and-models.md`.
- **Build**: `plugins/embedders/sentence_transformers.py` (CPU, thread count from settings, batching, query instruction in `embed_query` only), `plugins/embedders/ollama.py`, `plugins/embedders/litellm.py` (hosted, `dimensions=1024`, retries on rate limits). A start-up check that the model's output size equals `embedding_dimensions`.
- **Check**: The instruction is added to queries and **not** to documents (unit test). Each embedder returns 1024 numbers per text. Wrong dimensions → clear start-up error. In CI, a fake embedder returns fixed vectors; the real local model runs in one slow test marked `@pytest.mark.models`.
- **Needs**: 1.4

### 1.8 Personal-data screening 🔒
- **Read**: DESIGN §8.4.
- **Build**: `plugins/pii/presidio.py`: English set-up, built-in recognizers, custom patterns from settings, combination scoring, `screen()` and `redact()`. Findings store entity types, counts and positions, never raw values.
- **Check**: Fixtures: salary spreadsheet with names → sensitive; national ID numbers → sensitive; meeting notes with names only → not sensitive (default); `redact()` output contains `[PERSON]` and none of the original names.
- **Needs**: 1.4

### 1.9 Connector base, upload connector and `lumen ingest`
- **Read**: DESIGN §8.2, §9 (intro). 02-REUSE §2 (Onyx interface).
- **Build**: `lumen/connectors/base.py` (interface and data classes from §8.2), `connectors/common.py` (HTTP client with timeouts, retries, `Retry-After`, rate limit, error redaction), connector registry (a plugin type like §2.1). Upload connector (files, folders as relative paths, ZIP with the limits in §8.3). `lumen ingest <folder> [--source NAME] [--access role:finance]` creates or reuses an upload source and queues every file.
- **Check**: `lumen ingest ./tests/fixtures/docs` → one document per file with status `queued` and one job each. A ZIP bomb fixture is rejected with a clear error.
- **Needs**: 1.2, 1.3

### 1.10 Process a document end to end
- **Read**: DESIGN §8.1, §8.4 (policies), §8.7, §8.8, §6.3.
- **Build**: the `process_document` job using the plugins: fetch → extract → hash check → screen (`review` / `redact` / `allow`) → access decision (override → access rules → default) → chunk → embed → save in one transaction. Deletions. Status updates with readable errors. `lumen sources` and `lumen documents` commands to list them with status.
- **Check**: `lumen ingest` → documents become `indexed` with chunks and embeddings; a salary sheet becomes `held` with no chunks. Re-ingesting the same files → no new embedding calls. Changing one file → only its chunks change. Deleting → chunks gone. A concurrent reader never sees a mix of old and new chunks.
- **Needs**: 1.6, 1.7, 1.8, 1.9

### 1.11 Search from the command line
- **Read**: DESIGN §6.4 (lock 1), §10.2, §10.3.
- **Build**: `lumen/access/filters.py` `visible_chunks(principals)` (the only place access conditions are written). `lumen/search/hybrid.py` (§10.2) and `lumen/search/rerank.py` with the `Reranker` plugins (`sentence_transformers`, `litellm`, `none`). `lumen search "question" [--as everyone,role:finance] [--explain]` prints the top passages with document titles, scores and why each was visible.
- **Check**: Exact product codes are found (keyword part); paraphrased questions are found (vector part); `--as everyone` never shows chunks restricted to `role:finance` (property test with random data); reranking improves top-5 on the spike questions (print both numbers).
- **Needs**: 1.10

**Milestone M1**: write and run `docs/demos/M1.md` (`lumen init`, `lumen ingest`, `lumen search`, on a laptop without Docker).

---

## Phase 2: Ingestion portal

### 2.1 Admin sign-in (local accounts) 🔒
- **Read**: DESIGN §5.1 (`sessions`), §19.1, §19.2.
- **Build**: argon2id passwords; `POST /api/auth/login`, `POST /api/auth/logout`, `GET /api/me`; hashed session tokens; cookies (`HttpOnly; Secure` except on 127.0.0.1; `SameSite=Lax`); 8 h maximum, 30 min idle; CSRF header; login rate limit; `lumen create-admin`. `require_admin` dependency. `audit.write(...)`.
- **Check**: Wrong password; lock-out after 5 tries a minute; idle expiry; missing CSRF → 403; non-admin → 403 on admin endpoints; each admin change writes an audit row.
- **Needs**: 1.1

### 2.2 Sources and documents API
- **Read**: DESIGN §18 (sources, documents, review rows), §8.4 (reviewer choices).
- **Build**: admin endpoints: sources (create, list, update, delete with counts, test, sync now, upload, access rules, folder tree for uploads), documents (list with filters, detail with chunks, retry, exclude, access override), review queue (list held documents with finding types and positions, Approve / Redact / Restrict / Exclude, bulk), jobs (waiting, failed, retry). OpenAPI; `pnpm gen:api` in `frontend/shared/api/`.
- **Check**: API tests for each endpoint, including admin checks and audit rows. Each review decision leads to the right status, chunks and access. `pnpm gen:api` produces types without errors.
- **Needs**: 2.1, 1.10

### 2.3 Design tokens and UI kit
- **Read**: DESIGN §17.1. `docs/04-UX-CHECKLIST.md`. 02-REUSE §2 (shadcn/ui).
- **Build**: `frontend/shared/ui/`: `tokens.css` (light and dark), fonts, shadcn/ui components restyled with our tokens (Button, Input, Textarea, Select, Combobox, Checkbox, Switch, Dialog, Sheet, Popover, Tooltip, DropdownMenu, Tabs, Table with virtual scrolling, Badge, StatusChip, Toast, Skeleton, EmptyState, FileDrop, Breadcrumbs, PageHeader, Progress). Every portal-based component takes a `container` prop (DESIGN §16.3). A component gallery at `/dev/ui` (development only).
- **Check**: Light and dark screenshots of every component in the pull request. axe finds no violations. `04-UX-CHECKLIST.md` §1 ticked.
- **Needs**: 0.1 (can run in parallel with phase 1)

### 2.4 App shell and API client
- **Read**: DESIGN §1, §17.3 (navigation).
- **Build**: one React app with routes `/login`, `/portal/*` (chat and others come later); sign-in page; generated API client with a small wrapper (CSRF header, error toasts); portal navigation from §17.3 (only sections that exist are shown).
- **Check**: Playwright: sign in → portal home; signed-out users are sent to `/login`.
- **Needs**: 2.3, 2.1

### 2.5 Portal: home and sources
- **Read**: DESIGN §17.3 (Home, Sources).
- **Build**: home cards (sources syncing, documents waiting, held, failed, jobs waiting); sources list; **Add source** wizard driven by each connector's settings schema (JSON Schema → form); source page (settings, sync history, errors, documents, folder-to-role rules with a folder tree); drag-and-drop upload with per-file progress.
- **Check**: Following `docs/demos/M2.md`, someone new to the product adds an upload source, sets `/Finance/` to role `finance`, uploads a folder, and watches files become indexed, without help.
- **Needs**: 2.4, 2.2

### 2.6 Portal: documents and review
- **Read**: DESIGN §17.3 (Documents, Review).
- **Build**: documents table with filters; document page (preview, chunks, access, history, override, retry, exclude); review queue with highlighted findings, the four decisions and bulk actions; a **Try a search** box on the documents page that calls the search from 1.11 as the admin.
- **Check**: Playwright: a held salary sheet is restricted to `role:hr` and indexed; the decision appears in the audit log.
- **Needs**: 2.5

### 2.7 Portal: search and ingestion settings
- **Read**: DESIGN §12.1, §22 (`search`, `ingest`, `models`).
- **Build**: settings page for embedder, reranker, personal-data custom patterns, file limits and chunker; a **Test** button for the embedder and reranker (runs a sample and shows time and output size); a **Re-embed all** action with progress (DESIGN §8.6) when the embedding model changes; hosted provider credentials (encrypted).
- **Check**: Switching the reranker changes `lumen search --explain` scores; starting a re-embed keeps search working until it finishes.
- **Needs**: 2.5

### 2.8 Serve the web app from Python
- **Read**: DESIGN §21.
- **Build**: the built web app is copied into the Python package at build time and served by FastAPI (caching headers, strict Content-Security-Policy).
- **Check**: `uv build` produces a wheel; installing it on a clean laptop and running `lumen serve` serves the portal without Node installed.
- **Needs**: 2.5

### 2.9 First VM install (online)
- **Read**: DESIGN §21.2, §21.4. Assumption A4.
- **Build**: `deploy/vm/install.sh` (steps 1–6 of §21.2, with `--profile small|standard`), systemd units `lumen-api.service` and `lumen-worker.service`, the Caddyfile template, `lumen-upgrade`, and `docs/install/vm.md` written for an IT administrator. Hardening options and backups come in phase 11; keep the script simple and readable.
- **Check**: On a fresh Ubuntu 24.04 VM (4 vCPU, 16 GB): run the installer with `--profile small`, open `https://<host>`, run the M2 demo. Reboot the VM: both services come back on their own. Upgrade to a newer build with a new migration: data is intact.
- **Needs**: 2.8

### 2.10 Offline bundle
- **Read**: DESIGN §21.3, §21.4. 02-REUSE §1, §3.5.
- **Build**: `scripts/build_bundle.py` and `scripts/bundle_models.yaml` (pinned model revisions), producing `lumen-offline-<version>-linux-x86_64.tar.zst` with the layout in §21.3; `bin/verify.sh`; `install.sh --offline` and `--offline --upgrade`; offline settings (`HF_HUB_OFFLINE`, `TRANSFORMERS_OFFLINE`, Docling model folder); minisign signing (key from a CI secret); a CI job that builds the bundle on each release tag. Add the Windows laptop zip if time allows (otherwise note it in PROGRESS.md for task 11.6).
- **Check**: Copy the bundle to a fresh Ubuntu 24.04 VM whose firewall blocks all outgoing traffic except to the internal package mirror (or with Postgres pre-installed), then run `verify.sh` and `install.sh --offline --profile small`. Ingest the sample documents, run a search in the portal, and confirm from the firewall log that nothing tried to reach the internet. Change one byte in a model file → `verify.sh` fails. The license check covers everything in the bundle.
- **Needs**: 2.9, 0.3

**Milestone M2**: `docs/demos/M2.md` on a laptop without Docker, and on a VM installed from the offline bundle.

---

## Phase 3: Connectors (content)

Each connector is separate, so several developers can work on them at once. Every connector task delivers: settings and secrets models (shown in the wizard automatically), `test()`, change listing, `fetch()`, deletion detection, recorded-response tests (respx), `docs/connectors/<name>.md`. Access in this phase uses **portal roles** (folder/space/project/site rules). Reading permissions from source systems is in phase 4.

### 3.1 File server connector
- **Read**: DESIGN §9.1.
- **Build**: as designed, plus the folder tree endpoint (first two levels) and mounting instructions for Linux (`cifs-utils`, `/etc/fstab` with a credentials file) and Windows (UNC path).
- **Check**: A test folder with nested folders, renamed files, deleted files and an Office lock file (`~$report.docx`) syncs correctly; renames show as delete + add; lock files are ignored.
- **Needs**: 1.10

### 3.2 Website connector
- **Read**: DESIGN §9.2. 02-REUSE §2, §2.1 (porting rules).
- **Build**: port the crawling and content-extraction parts of Onyx's `web` connector (MIT) into `_vendor/onyx/`, wrapped in our interface; robots.txt, domain allow-list, limits; private-IP blocking in `connectors/common.py` (shared later by HTTP tools).
- **Check**: A local test site served by the test (30 pages, a sitemap, a robots.txt exclusion) is crawled correctly. `http://127.0.0.1` and `http://169.254.169.254` are refused unless `allow_private_network` is on.
- **Needs**: 1.10

### 3.3 SQL database connector (knowledge mode)
- **Read**: DESIGN §9.7.
- **Build**: knowledge mode (rows → short documents through a template); drivers for Postgres, MySQL, SQL Server (pyodbc) and Oracle; read-only check; incremental by `updated_at`. (Personal dataset mode is task 4.5.)
- **Check**: Integration test against Postgres in CI; mocked tests for the other drivers; a writable user triggers the warning.
- **Needs**: 1.10

### 3.4 Confluence content
- **Read**: DESIGN §9.3. 02-REUSE §2, §2.1.
- **Build**: port the content-fetching parts of Onyx's `confluence` connector (MIT): pagination, CQL incremental queries, storage format → HTML, attachments. Cloud first; Data Center behind a flag where APIs differ. `path` = `space:<KEY>/…` so space rules work.
- **Check**: Recorded responses for a space with 3 levels of pages, an attachment, an updated page, a deleted page. Incremental sync fetches only the updated page.
- **Needs**: 1.10

### 3.5 Jira content
- **Read**: DESIGN §9.5 (content part). 02-REUSE §2.
- **Build**: port content fetching from Onyx's `jira` connector (MIT): JQL incremental queries, issue fields, comments. `path` = `project:<KEY>`.
- **Check**: Recorded responses: 20 issues across 2 projects, one updated; comments appear in the document text; incremental sync fetches only the updated issue.
- **Needs**: 1.10

### 3.6 SharePoint / OneDrive content
- **Read**: DESIGN §9.6 (content part). 02-REUSE §2.
- **Build**: port content fetching from Onyx's `sharepoint` / `onedrive` connectors (MIT): Entra app sign-in with msal, sites and drives, Graph delta, file download. `path` = `site:<name>/<library>/<folder>`.
- **Check**: Recorded responses: delta sync with added, changed and deleted files; the delta token is saved and reused.
- **Needs**: 1.10

**Milestone M3**: `docs/demos/M3.md`: connect a file share, a website, a SQL table, a Confluence space, a Jira project and a SharePoint library from the portal; set roles per folder/space/project/site; see everything indexed.

---

## Phase 4: People, access and source permissions

### 4.1 OIDC sign-in with groups 🔒
- **Read**: DESIGN §5.1, §19.2.
- **Build**: the remaining tables of §5.1 (`groups`, `group_members`, `role_grants`, `source_identities`); Authlib OIDC flow (`/api/auth/oidc/start`, `/callback`, PKCE); users matched or created by email; group claim synced at each login; OIDC settings page in the portal.
- **Check**: A mock OIDC server in the test signs a user in with groups `[eng, all-staff]`; memberships match; removing a group from the claim removes the membership on next login.
- **Needs**: 2.1

### 4.2 Principals 🔒
- **Read**: DESIGN §6.2.
- **Build**: `lumen/access/principals.py` exactly as in §6.2, 60 s cache cleared on membership changes, empty set for suspended/deleted users, `{public}` for anonymous; `current_context()` dependency.
- **Check**: Unit tests: direct role, role through a group grant, source group, suspended → empty, anonymous → `{public}`, cache cleared after a change.
- **Needs**: 4.1

### 4.3 Row-level security 🔒
- **Read**: DESIGN §6.4 (lock 2), §5.6.
- **Build**: the policies of §6.4 for `chunks` and `documents` in a migration; `lumen/db/session.py` with `user_session(principals, user_id)`, `worker_session()`, `admin_session()`; switch search (1.11) to run inside `user_session`; add the app-side check (lock 3, `AccessViolation`).
- **Check**: A `lumen_app` session without settings sees 0 chunks; `access={role:finance}` is visible with `{everyone, role:finance}` and not with `{everyone}`; a test-only patch that removes the SQL filter is still caught by RLS.
- **Needs**: 4.2, 1.11

### 4.4 Access rules, explainer and View as 🔒
- **Read**: DESIGN §6.3, §6.5.
- **Build**: re-applying access when rules or overrides change (a job updating `documents.access` and `chunks.access` together); the **Why can these people see it?** explanation; `POST /api/admin/access/view-as` (audited); portal pages People & roles (users, groups, roles, role grants, **View as**).
- **Check**: Changing a folder rule changes search results within seconds. **View as** results equal that user's real search (property test across random users and questions).
- **Needs**: 4.3, 2.6

### 4.5 Personal datasets 🔒
- **Read**: DESIGN §5.3, §9.7 (personal dataset mode).
- **Build**: `personal` schema and row-level security for `personal.records`; dataset set-up API and portal page; import from a CSV/XLSX marked "personal dataset" and from the SQL connector's personal dataset mode; owner matching by email; rows encrypted with `crypto/box.py`; unmatched rows page.
- **Check**: A 1,000-row HR file creates records owned by matched users; unknown emails go to unmatched; **no** value from the file appears in `chunks` (test searches chunk text for every value); a user can read only their own records under `user_session`.
- **Needs**: 4.3, 3.3

### 4.6 Confluence permissions 🔒 (clean-room)
- **Read**: DESIGN §9.4. 02-REUSE §2.2.
- **Build**: `connectors/confluence/permissions.py` from Atlassian's public REST docs only: space viewers, read restrictions on the page and its ancestors, group expansion, intersection, `everyone` for anonymous or all-users spaces, fail-closed handling, a 15-minute permission sync, user matching by email. Spike Data Center endpoints and record findings in `docs/adr/`.
- **Check**: Recorded-response tests: open space → group principals; restricted page → user list; grandparent restriction → inherited; user with no email match → no access and listed as unmatched; API error → `{}` and a warning. PROGRESS.md lists the docs used and "no restricted code consulted".
- **Needs**: 3.4, 4.3

### 4.7 Jira permissions 🔒 (clean-room)
- **Read**: DESIGN §9.5 (permissions part).
- **Build**: the *find users with permissions* approach per project, and per issue for issues with a security level; caching per sync run; fail closed.
- **Check**: Recorded responses: a project visible to 12 users; an issue with a security level visible to 3 → exactly those 3.
- **Needs**: 3.5, 4.3

### 4.8 SharePoint permissions 🔒 (clean-room)
- **Read**: DESIGN §9.6 (permissions part).
- **Build**: item permissions through Graph, Entra groups, SharePoint site group expansion, sharing links, fallback to portal roles per site on errors.
- **Check**: Recorded responses: shared with an Entra group → `group:entra:<id>`; with a site group → users; organization link → `everyone`; failed permission read → portal roles and a warning.
- **Needs**: 3.6, 4.3

### 4.9 Unmatched people and permission sync health
- **Read**: DESIGN §6.3, §17.3 (People & roles).
- **Build**: unmatched people page (suggest matches by email, manual linking); per-source permission sync status (last run, errors, documents set to nobody).
- **Check**: Linking an unmatched Confluence user gives them access to their pages after the next permission sync.
- **Needs**: 4.6, 4.4

### 4.10 Optional: SCIM and Microsoft Graph group sync
- **Read**: DESIGN §19.2.
- **Build**: `/scim/v2/Users` and `/scim/v2/Groups` with a bearer token set in the portal; a `graph_group_sync` scheduled job.
- **Check**: Recorded SCIM requests from Entra ID and Okta documentation examples create, update and deactivate users; deactivated users lose access immediately.
- **Needs**: 4.2

---

## Phase 5: Search and chat backend

### 5.1 LLM gateway: chat
- **Read**: DESIGN §12, §12.1.
- **Build**: `model_providers` and `model_profiles` tables; `stream_chat`, `complete_json`, fallbacks, timeouts, usage and cost recording; the **Test** function.
- **Check**: With a fake provider: primary returns 500 → fallback answers in the same request; Test fills `capabilities` for fake models with and without tools.
- **Needs**: 1.3

### 5.2 Answering a message
- **Read**: DESIGN §10.1, §10.4, §10.5, §10.6 (`search_knowledge` only).
- **Build**: `conversations`, `messages`, `answer_traces` tables; `lumen/chat/turn.py` (steps 1–10; handover, memory and other tools as empty hooks); prompt files; citation clean-up; confidence.
- **Check**: With a fake model: sources in `<source>` tags plus the fixed rules; `[9]` removed when only 3 sources exist; low confidence when the model says it lacks information; "hello" runs no search.
- **Needs**: 5.1, 4.3

### 5.3 Conversations API and streaming
- **Read**: DESIGN §18, §18.1.
- **Build**: conversation and message endpoints, the event stream, stop, regenerate, feedback, automatic titles. Message content encrypted with `crypto/box.py`.
- **Check**: The stream reads `start → status → token… → citations → done`; stop ends the model call within 1 s; users can't read each other's conversations.
- **Needs**: 5.2

### 5.4 Files and images in chat
- **Read**: DESIGN §11.
- **Build**: `chat_files`, `chat_file_chunks`; upload endpoint; image path (vision or OCR fallback); document path searched only in that conversation; clean-up job.
- **Check**: An image question works with a fake vision model and degrades with the stated message without one; a chat file's content never appears in another conversation.
- **Needs**: 5.3

### 5.5 Personal-data tools 🔒
- **Read**: DESIGN §10.6, §6.4 (admin lookup).
- **Build**: `get_my_record` (in `user_session`), `lookup_person_record` (admin roles, reason, `admin_session`, audit), the fallback path for models without tools.
- **Check**: User A gets A's leave balance; asking about B gets a refusal and B's value appears nowhere in the response or stream; an HR admin can look B up with a reason, and it's audited.
- **Needs**: 5.2, 4.5

### 5.6 Access leak test suite 🔒
- **Read**: DESIGN §20 (access leak tests).
- **Build**: `backend/tests/access_leak/`: a fictional company generator (40 users, 6 roles, folder rules, restricted pages, two personal datasets, documents with hidden personal data), 200+ tricky questions, and checks that answers, citations, stream events and tool results never contain values the user isn't entitled to. Runs in CI on pull requests touching `access/`, `search/`, `chat/`, `tools/`, `memory/`, `connectors/`, `pii/`.
- **Check**: The suite passes. Deliberately removing `visible_chunks` from a query in a local branch makes it fail (record this in PROGRESS.md).
- **Needs**: 5.5, 4.4

### 5.7 Reference quality test set
- **Read**: DESIGN §20 (quality tests).
- **Build**: grow the spike questions into `eval/datasets/reference/` (about 200 documents and 100 questions with expected sources; record document sources and licenses in `SOURCES.md`); `eval/run.py` (right source in top 8, faithfulness with Ragas, citation accuracy); nightly CI job and on pull requests touching `search/` or `chat/`.
- **Check**: `uv run python -m eval.run --dataset reference` prints scores and saves a report.
- **Needs**: 5.3

**Milestone M4**: `docs/demos/M4.md`: three users (employee, finance, HR admin) sign in through OIDC and get correctly different cited answers over the API, including Confluence pages restricted at the source.

---

## Phase 6: Chat screen and remaining portal pages

### 6.1 Chat screen
- **Read**: DESIGN §17.2. 02-REUSE §2 (assistant-ui, LibreChat patterns).
- **Build**: `/chat`: conversation list, assistant-ui thread connected to our stream, citation chips with hover cards, source panel, input with attachments and image paste, stop, copy, regenerate, feedback with reasons, empty state with suggested questions, low-confidence hint, placeholders for `confirm_tool` and `offer_human`.
- **Check**: Playwright: sign in → ask → cited answer streams → hover a citation → open the source panel → thumbs down with a reason. Lighthouse performance ≥ 90, accessibility 100.
- **Needs**: 5.3, 2.4

### 6.2 Portal: AI models, settings and audit
- **Read**: DESIGN §12, §17.3 (AI models, Settings, Audit).
- **Build**: providers, profiles, **Test** button, default profile, Ollama model list and download, usage and cost; company and assistant names, persona, SMTP, retention; audit search and CSV export.
- **Check**: Switching the default profile changes the model in the next chat's `start` event; changing the assistant name changes the greeting.
- **Needs**: 5.1, 2.4

---

## Phase 7: Widget

### 7.1 The `<lumen-chat>` element
- **Read**: DESIGN §16.1, §16.3. 02-REUSE §2 (AnythingLLM embed).
- **Build**: `frontend/widget/`: port the AnythingLLM embed loader and bubble behaviour (MIT header and LICENSE in `src/vendor/anythingllm-embed/`), Shadow DOM custom element, styles inside the shadow root, shared chat components, modes bubble / inline / panel, host API and events, lazy extras, bundle size check in CI (≤ 150 KB gzipped).
- **Check**: `examples/host-page/index.html` with aggressive global CSS → the widget looks unchanged and doesn't affect the page; tooltips and menus inside the widget are styled; works in Chrome, Edge, Firefox and Safari.
- **Needs**: 6.1

### 7.2 Widget sign-in 🔒
- **Read**: DESIGN §16.2.
- **Build**: `widgets` table and API; `POST /api/widget/session` with every check; anonymous mode; CORS limited to allowed origins; token examples for Node, Python, Java and C# in `docs/widget/`.
- **Check**: Expired, reused, wrong-origin, wrong-signature and suspended-user tokens are rejected; a token with `"groups": ["admin"]` grants nothing extra; anonymous sessions see only `public` documents.
- **Needs**: 7.1, 4.2

### 7.3 Widget settings in the portal
- **Read**: DESIGN §17.3 (Widget).
- **Build**: allowed sites, appearance with live preview, greeting and suggested questions, anonymous switch, handover settings, model profile, embed code, signing secret (shown once, rotate).
- **Check**: Changing the accent colour updates the preview immediately and the example host page on reload.
- **Needs**: 7.2, 6.2

---

## Phase 8: Live tools (MCP)

### 8.1 Tool registry and tool calls
- **Read**: DESIGN §13, §10.6.
- **Build**: `tools` table and API, filtering by principals, the tool-call loop (max 4 rounds), confirmation flow, result size limit, result screening, `<tool_result>` wrapping, audit.
- **Check**: A tool marked `needs_confirmation` runs only after confirmation and never after cancel; a user without permission never sees the tool in the model request.
- **Needs**: 5.2

### 8.2 MCP client and the CAD mock
- **Read**: DESIGN §13.
- **Build**: MCP client (streamable HTTP and stdio), tool listing, health check; `examples/mcp-cad-mock/` with `search_parts`, `get_assembly`, `get_revisions`.
- **Check**: Connecting the mock lists three tools; "what changed in the latest revision of assembly A-1042?" calls the right tool and cites its result.
- **Needs**: 8.1

### 8.3 HTTP tools and the tools page
- **Read**: DESIGN §13, §17.3 (Tools).
- **Build**: HTTP tool definitions, shared private-IP blocking (from 3.2), portal Tools page with a test panel.
- **Check**: An admin registers the CAD mock and one HTTP tool, restricts one to `role:engineering`, and tests both.
- **Needs**: 8.2, 2.4

---

## Phase 9: Memory and consent

### 9.1 Consent
- **Read**: DESIGN §14.1.
- **Build**: `consents` table and API, versioned policy text, consent card in chat and widget, `/me` settings page (switches, memory list, delete, delete all, export, per-conversation switch).
- **Check**: No consent → no memory job runs; a new policy version shows the card again.
- **Needs**: 6.1

### 9.2 Memory creation and use 🔒
- **Read**: DESIGN §14.2, §14.3.
- **Build**: `memories` table with row-level security; `extract_memories` job; consent, personal-data and duplicate filters; `needs_access`; recall; expiry clean-up.
- **Check**: A preference from conversation 1 is applied in conversation 2; a memory from a restricted document stops being used when the user loses that role; memory cases added to the access leak suite, which still passes.
- **Needs**: 9.1, 5.6

---

## Phase 10: Human handover

### 10.1 Live updates (WebSocket)
- **Read**: DESIGN §15.4.
- **Build**: `GET /api/live` with session or widget sign-in, subscriptions per conversation and for the agent queue, `LISTEN/NOTIFY` between processes.
- **Check**: With two API processes, a message through one reaches a browser on the other in under 300 ms.
- **Needs**: 5.3

### 10.2 Handover states and triggers
- **Read**: DESIGN §15.1, §15.2.
- **Build**: `handover_events` table; state changes with checks; the four triggers; offer vs automatic; `request_human` tool; `offer_human` event.
- **Check**: One unit test per trigger (fake clock for the time limit); invalid transitions raise errors.
- **Needs**: 10.1

### 10.3 Agent console
- **Read**: DESIGN §15.3.
- **Build**: `/agent`: Available/Away, queue, pick (first click wins), transcript, sources used, AI summary, notes, **Suggest reply** (draft only), reply, return to assistant, close; browser notifications; wait alerts.
- **Check**: Playwright with two browsers: user asks for a person in the widget → agent picks it and replies → user sees the agent's name and reply → agent returns it → the assistant answers the next question.
- **Needs**: 10.2, 2.3

### 10.4 User side of handover and out-of-hours
- **Read**: DESIGN §15.2, §15.3, §17.2.
- **Build**: offer card, waiting message, agent messages in the thread, cancel; business hours; "leave a message" form; email to the support address; handover settings page.
- **Check**: Outside business hours the user gets the form and the support address receives the email (test SMTP server).
- **Needs**: 10.3

---

## Phase 11: Security, encryption, VM install

### 11.1 Key providers and rotation 🔒
- **Read**: DESIGN §19.3.
- **Build**: key providers (`keyring`, `systemd`, `file`; optional `azure_keyvault`, `aws_kms`, `vault`) behind the `crypto/box.py` from 1.3; `lumen keys rotate`; re-encryption job; encryption of stored original files.
- **Check**: Raw bytes of `messages.content_enc`, `personal.records.data_enc` and stored files aren't readable; after rotation everything is still readable; removing the master key makes the app refuse to start.
- **Needs**: 1.3

### 11.2 Security hardening 🔒
- **Read**: DESIGN §19.1.
- **Build**: security headers and Content-Security-Policy, CORS, rate limits on chat and login, upload checks and parsing in a separate process with limits, final log redaction review.
- **Check**: `backend/tests/security/` has a test for each row of DESIGN §19.1; an OWASP ZAP baseline scan of a local install has no high-risk findings.
- **Needs**: phases 7–10

### 11.3 Data rights and retention
- **Read**: DESIGN §19.4.
- **Build**: user export, full user deletion, retention clean-up jobs.
- **Check**: Deleting a user removes their conversations, messages, memories, records and files; an audit row remains without content.
- **Needs**: 9.2

### 11.4 Hardened VM install
- **Read**: DESIGN §21.2, §19. Assumption A4.
- **Build**: add to the installer from 2.9: systemd hardening options (`ProtectSystem=strict`, `NoNewPrivileges=yes`, `PrivateTmp=yes`, memory limits), secrets as systemd credentials, separate database roles' passwords, firewall guidance, RHEL 9 notes. Update `docs/install/vm.md`.
- **Check**: On fresh Ubuntu 24.04 VMs with both profiles (online and offline install): run the M4 demo; `systemd-analyze security lumen-api` shows a low exposure score; upgrade with a migration keeps data intact.
- **Needs**: 11.1, 2.10

### 11.5 Backups and restore
- **Read**: DESIGN §21.2 (step 7).
- **Build**: `lumen backup` / `lumen restore`, nightly systemd timer, encrypted archives, folder or S3-compatible target, retention.
- **Check**: Back up, destroy the database and files, restore, and the M4 demo still works. Steps in `docs/install/backup-restore.md`.
- **Needs**: 11.4

### 11.6 Release bundles for the full product
- **Read**: DESIGN §21.3.
- **Build**: extend the bundle build for everything added since 2.10 (chat, widget, tools); build `linux-aarch64` as well; build the Windows laptop zip (embedded Postgres and models) for offline demos; build the optional offline chat add-on (Ollama + `qwen3:8b` / `qwen3:4b`) with its own licenses folder; document both in `docs/install/offline.md`.
- **Check**: The networking-blocked install test from 2.10 passes for the full product, including a chat answered by the offline chat add-on; the Windows zip runs the M2 demo on a laptop with Wi-Fi turned off.
- **Needs**: 11.4

**Milestone M5**: `docs/demos/M5.md` on a VM.

---

## Phase 12: Quality, polish and release

### 12.1 Quality pages
- **Read**: DESIGN §17.3 (Quality), §20.
- **Build**: thumbs-down inbox, answer traces view, conversation review (only with consent), customer test sets built from bad answers and run from the portal.
- **Check**: An admin turns three thumbs-down answers into a test set and runs it after switching models; scores shown side by side.
- **Needs**: 5.7, 6.2

### 12.2 UX review
- **Read**: `docs/04-UX-CHECKLIST.md`.
- **Build**: review every screen in light and dark, desktop and mobile width; fix what fails.
- **Check**: Checklist fully ticked, screenshots in `docs/design-review/`.
- **Needs**: phases 6, 7, 10

### 12.3 Load test
- **Read**: DESIGN §1.2, §24.
- **Build**: k6 scripts for 100 users chatting (fake streaming model) and search under load; an ingestion run of 10k documents.
- **Check**: DESIGN §1.2 targets met on the reference VM for each profile (`small` with 100 users and 20k documents, `standard` with 500 users and 100k documents); memory stays under 80% (DESIGN §21.4); results in `docs/perf/`.
- **Needs**: 11.4

### 12.4 Documentation and release
- **Read**: everything.
- **Build**: user, admin, connector, widget and VM guides; API reference; `THIRD_PARTY_NOTICES.md`; CHANGELOG; final license check; version 1.0.0 wheel.
- **Check**: A colleague new to the project installs it on a VM and connects a source using only the guides.
- **Needs**: all

---

## Definition of done (every task)

- [ ] All **Check** items pass, and the developer ran them personally.
- [ ] ruff, mypy, eslint and prettier pass; tests added; CI green.
- [ ] License check passes; ported code has its header and LICENSE file.
- [ ] No secrets, message text or personal data in logs or errors.
- [ ] Works in a local run without Docker (unless the task is VM-only).
- [ ] New swappable parts are plugins (DESIGN §2.1); no module reaches into another module's internals.
- [ ] Access leak suite passes (once it exists, task 5.6) if the task touches `access/`, `search/`, `chat/`, `tools/`, `memory/`, `connectors/` or `pii/`.
- [ ] UI tasks: light and dark checked, keyboard works, axe clean, UX checklist items ticked.
- [ ] 🔒 tasks: reviewed by the senior engineer.
- [ ] `docs/PROGRESS.md` updated; any design change written as a short ADR in `docs/adr/`.
