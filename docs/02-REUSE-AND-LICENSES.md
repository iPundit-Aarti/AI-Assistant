# 02: Reuse and license register

The product is sold as closed source (decision C2). This document lists **everything we use, port, or learn from**, its license, and the rules that keep us clear of license conflicts.

> Licenses were checked in November 2026 against each project's LICENSE file or package metadata. Licenses change: the automated check in task 0.3 re-verifies them on every build, and this table MUST be re-checked before each release.
>
> This is engineering guidance, not legal advice. Have the company's legal counsel approve the allow-list (§1) once before the first release.

## 1. License policy

| Category | Licenses | Rule |
|---|---|---|
| **Allowed** | MIT, Apache-2.0, BSD-2-Clause, BSD-3-Clause, ISC, PostgreSQL, PSF-2.0, Python-2.0, Zlib, 0BSD, Unlicense, CC0-1.0, HPND / MIT-CMU (Pillow) | Use, modify, port, and ship. Keep copyright and license notices. For Apache-2.0, also keep any `NOTICE` file contents. |
| **Allowed, unmodified only** | MPL-2.0 (for example `certifi`, parts of `tqdm`) | Use as an installed dependency. Don't copy MPL files into our code. If we ever modify an MPL file, that file's changes must be published. |
| **Fonts** | SIL OFL-1.1 (Inter, JetBrains Mono) | Bundle freely; don't sell the fonts on their own. |
| **Runtime libraries inside binary wheels** | GPL-3.0 **with the GCC Runtime Library Exception** (for example `libgomp` inside the PyTorch CPU wheel) | Allowed: the exception explicitly permits shipping these runtime libraries with non-GPL software. Only this exact exception qualifies. |
| **Not allowed** | GPL (any version), AGPL, LGPL, SSPL, BUSL, Elastic License (ELv2), Commons Clause, CC-BY-NC, "source-available" or enterprise licenses (for example Onyx `ee/`, LiteLLM `enterprise/`, Chatwoot `enterprise/`), Open WebUI's branding clause | Never install, ship, port, or copy. CI fails if one appears (task 0.3). |
| **Ask first** | Any license not listed above; dual-licensed packages; model weights with custom licenses | Write it in `docs/PROGRESS.md` under **Blocked** and ask the product owner. |

LGPL is excluded even though using an unmodified LGPL library is often acceptable, to keep the rule simple for the team. This is why we use **asyncpg** instead of psycopg, **our own job queue** instead of Procrastinate (which needs psycopg), and **python-ldap** (when LDAP arrives in v1.1) instead of ldap3.

## 2. Projects we port code from or reverse-engineer

"**Port**" = copy code and adapt it, keeping the original license header. "**Study**" = read to understand behaviour, then write our own code. "**Clean-room**" = write from public vendor documentation **without opening** the restricted code.

| Project | License (verified) | What we take | How | Where it goes |
|---|---|---|---|---|
| **Onyx** (`onyx-dot-app/onyx`) | MIT for everything **outside** `ee/` folders. `backend/ee/`, `web/src/app/ee/`, `web/src/ee/` are under the proprietary Onyx Enterprise License: production use needs a paid subscription, and copying is only allowed for development and testing. | Connector interface ideas (`backend/onyx/connectors/interfaces.py`); **content** fetching for `confluence`, `jira`, `sharepoint`, `onedrive`, `web` (pagination, checkpoints, rate-limit handling, attachment handling, HTML cleanup) | **Port** (MIT) | `backend/lumen/_vendor/onyx/` with Onyx's MIT LICENSE file; each ported file starts with a header naming the source file and commit |
| Onyx permission sync (`backend/ee/onyx/external_permissions/{confluence,jira,sharepoint,...}`) | **Proprietary** (Onyx Enterprise License) | **Nothing** | **Clean-room**: we implement Confluence, Jira and SharePoint permission reading from Atlassian and Microsoft public API documentation only (01-DESIGN §9.4–9.6). Developers and agents working on these tasks MUST NOT open any `ee/` folder. | `backend/lumen/connectors/*/permissions.py` |
| **RAGFlow** (`infiniflow/ragflow`) | Apache-2.0 | Ideas: per-document-type chunking templates (manual, Q&A, table, paper); the chunk viewer in the admin UI (see chunks, turn a chunk off) | **Study** (we use Docling for parsing, so no DeepDoc code is needed) | Our own `ingest/chunking.py`; portal document page |
| **AnythingLLM embed** (`Mintplex-Labs/anythingllm-embed`) | MIT | Widget loader pattern: script tag with `data-*`/attribute options, bubble button, positioning, open/close behaviour, window sizing, greeting and default messages | **Port** the loader and bubble logic (React 18, Vite, Tailwind, same family as ours); replace its API layer and add Shadow DOM and our sign-in | `frontend/widget/src/vendor/anythingllm-embed/` with MIT LICENSE |
| **LibreChat** (`danny-avila/LibreChat`) | MIT | Chat UX patterns: conversation list (`Conversations`, `Nav`), message rendering (`Messages`), input with attachments (`Input`), side panel (`SidePanel`), code blocks | **Study**, and **port** small components only if they are self-contained (LibreChat's state management is different from ours) | `frontend/shared/chat/` (ported files keep the MIT header) |
| **assistant-ui** (`assistant-ui/assistant-ui`) | MIT | Chat thread, composer, message, attachments, streaming, markdown primitives | **Use as a library** (`@assistant-ui/react`, `@assistant-ui/react-markdown`); do not use its paid "Assistant Cloud" service | dependency |
| **shadcn/ui** | MIT | Base components (button, dialog, table, form, sheet, tabs, toast…) | **Copy** (that's how shadcn is meant to be used) | `frontend/shared/ui/` |
| **Open WebUI** | BSD-3 **plus a branding clause** (branding may not be removed above 50 users) | **Nothing.** Don't copy code or assets. | — | — |
| **Dify** | Apache-2.0 with added conditions (multi-tenant and branding limits) | **Nothing** | — | — |
| **Arize Phoenix** | Elastic License 2.0 (not open source) | **Nothing**; we build simple answer traces in Postgres instead | — | — |
| **Chatwoot** | MIT outside `enterprise/` | Not used in v1 (native handover is simpler). If added later as an integration, talk to its API only; never copy code. | — | — |
| **Procrastinate** | MIT, but needs psycopg (LGPL) | Ideas only: job table design, `SKIP LOCKED` worker loop, retry backoff | **Study** | `backend/lumen/jobs/` |

### 2.1 Rules for porting code

1. Copy only from the paths named above, at a specific commit. Record the commit hash in the file header:
   ```python
   # Ported from onyx-dot-app/onyx @ <commit> backend/onyx/connectors/confluence/onyx_confluence.py
   # Original: Copyright (c) DanswerAI / Onyx contributors, MIT License (see _vendor/onyx/LICENSE).
   # Changes: removed Onyx config/logging imports, adapted to lumen.connectors.base.
   ```
2. Put the project's original LICENSE file next to the ported code (`_vendor/<project>/LICENSE`) and add the project to `THIRD_PARTY_NOTICES.md`.
3. Never copy from `ee/`, `enterprise/` or any folder with a different LICENSE file. Before porting, check the folder and its parents for a LICENSE file.
4. Strip the original project's telemetry, analytics, feature flags and brand names.
5. Ported code must pass our lint, type and test rules like our own code.

### 2.2 Clean-room rules (Confluence, Jira and SharePoint permissions)

- Use only the vendors' public documentation (Atlassian REST API docs, Microsoft Graph and SharePoint REST docs) and responses from test accounts.
- In `docs/PROGRESS.md`, record for each permission task: "Clean-room: written from <doc URLs>; no restricted code consulted."
- An agent prompt for these tasks MUST include: "Do not read any file under an `ee/` folder of Onyx or any other project."

## 3. Dependency register

### 3.1 Backend (Python)

| Package | Purpose | License |
|---|---|---|
| fastapi, starlette | Web framework | MIT, BSD-3 |
| uvicorn | Server | BSD-3 |
| sse-starlette | Streaming responses | BSD-3 |
| pydantic, pydantic-settings | Data models, config | MIT |
| sqlalchemy | Database toolkit | MIT |
| asyncpg | Postgres driver | Apache-2.0 |
| alembic | Migrations | MIT |
| pgvector (Python package) | Vector type for SQLAlchemy | MIT |
| pgserver | Embedded Postgres + pgvector for local runs | Apache-2.0 (verify bundled Postgres = PostgreSQL License, pgvector = PostgreSQL License) |
| croniter | Cron schedules | MIT |
| httpx | HTTP client | BSD-3 |
| tenacity | Retries | Apache-2.0 |
| docling (+ extras: PDF via docling-parse / pypdfium2, Office, HTML, RapidOCR ONNX) | Document parsing | MIT (docling, docling-core, docling-parse); pypdfium2 Apache-2.0 / BSD-3; rapidocr Apache-2.0; onnxruntime MIT. **Do not install** audio/video/ASR extras. |
| python-docx, openpyxl, python-pptx | Fallback Office parsing | MIT |
| presidio-analyzer, presidio-anonymizer | Personal-data detection | MIT |
| spacy + en_core_web_lg | Language model for Presidio | MIT |
| tiktoken | Token counting | MIT |
| litellm (core package only) | LLM gateway | MIT outside `enterprise/`. **Do not install** `litellm-enterprise` or use enterprise features. Pin exact versions with hashes (`uv.lock`). |
| sentence-transformers | Local embeddings and reranking | Apache-2.0 |
| transformers, huggingface-hub, tokenizers, safetensors | Model loading (used by sentence-transformers and Docling) | Apache-2.0 |
| torch (CPU build) | Runs the local models (already required by Docling's layout models) | BSD-3-Clause |
| mcp | MCP client | MIT |
| authlib | OIDC | BSD-3 |
| pyjwt | Widget tokens | MIT |
| argon2-cffi | Password hashing | MIT |
| cryptography | Encryption | Apache-2.0 / BSD-3 |
| keyring | OS key store | MIT |
| structlog | Logging | MIT / Apache-2.0 |
| prometheus-client | Metrics | Apache-2.0 |
| opentelemetry-sdk (optional) | Trace export | Apache-2.0 |
| typer | CLI | MIT |
| atlassian-python-api (if the ported Onyx code needs it) | Confluence/Jira client | Apache-2.0 |
| msal | Microsoft sign-in for Graph | MIT |
| aiomysql / PyMySQL | MySQL | MIT |
| pyodbc | SQL Server (customer installs Microsoft ODBC Driver 18 separately; we don't ship it) | MIT |
| oracledb | Oracle | Dual-licensed: Apache-2.0 or UPL-1.0; Lumen selects Apache-2.0 (product-owner approved 2026-12-02) |
| aiosmtplib | Email for out-of-hours handover | MIT |
| **Dev only**: pytest, pytest-asyncio, respx, ruff, mypy, pip-licenses, ragas | Testing, linting, license check, quality tests | MIT / Apache-2.0 |

**Not allowed (watch for them as hidden dependencies)**: psycopg / psycopg2 (LGPL), ldap3 (LGPL), pymssql (LGPL), PyMuPDF / fitz (AGPL), chardet (LGPL), text-unidecode (GPL/Artistic), arize-phoenix (ELv2), any `*-enterprise` package.

### 3.2 Frontend (JavaScript/TypeScript)

| Package | Purpose | License |
|---|---|---|
| react, react-dom | UI | MIT |
| vite, @vitejs/plugin-react | Build | MIT |
| typescript | Language | Apache-2.0 |
| @tanstack/react-router, @tanstack/react-query, @tanstack/react-table, @tanstack/react-virtual | Routing, data, tables | MIT |
| tailwindcss | Styling | MIT |
| radix-ui primitives (through shadcn/ui) | Accessible components | MIT |
| @assistant-ui/react, @assistant-ui/react-markdown | Chat UI | MIT |
| react-markdown, remark-gfm, rehype-sanitize | Markdown | MIT |
| shiki | Code highlighting (lazy loaded) | MIT |
| mermaid | Diagrams in answers (lazy loaded) | MIT |
| lucide-react | Icons | ISC |
| zod, react-hook-form | Forms | MIT |
| openapi-typescript, openapi-fetch | Generated API client | MIT |
| @fontsource/inter, @fontsource/jetbrains-mono | Fonts | OFL-1.1 (fonts), MIT (packages) |
| **Dev only**: vitest, @testing-library/react, playwright, @axe-core/playwright, eslint, prettier, license-checker-rseidelsohn | Testing, linting, license check | MIT / Apache-2.0 / BSD-3 / MPL-2.0 (axe-core, unmodified) |

### 3.3 System software (installed, not shipped inside our product)

| Software | Purpose | License |
|---|---|---|
| PostgreSQL 16 | Database | PostgreSQL License |
| pgvector | Vector search extension | PostgreSQL License |
| Caddy | HTTPS reverse proxy | Apache-2.0 |
| Ollama (optional) | Local models | MIT |
| uv | Python installer | MIT / Apache-2.0 |
| cifs-utils, nfs-common | Mounting file shares (OS packages) | GPL. **Fine**: separate OS programs we call through the operating system, not linked or shipped in our product. The customer's OS installs them. |
| Microsoft ODBC Driver 18 (optional) | SQL Server | Microsoft license; the **customer** installs it |

### 3.4 AI models

| Model | Used for | License | Notes |
|---|---|---|---|
| `microsoft/harrier-oss-v1-0.6b` | Default embeddings candidate (1024 dims, 94 languages) | MIT (model card) | Needs a query instruction. No official Ollama build; run through sentence-transformers |
| `Qwen/Qwen3-Embedding-0.6B` | Default embeddings candidate (1024 dims, 100+ languages) | Apache-2.0 (model card) | Needs a query instruction. Also official in Ollama as `qwen3-embedding:0.6b` |
| `BAAI/bge-m3` | Fallback embeddings (1024 dims) | MIT (model card) | No instruction needed |
| `BAAI/bge-reranker-v2-m3` | Default reranker (multilingual) | Apache-2.0 (model card) | |
| `cross-encoder/ms-marco-MiniLM-L-6-v2` | Fast English reranker | Apache-2.0 | |
| `Qwen/Qwen3-Reranker-0.6B`, `mixedbread-ai/mxbai-rerank-base-v2` | Reranker candidates for the spike | Apache-2.0 (model cards) | One secondary source listed a different license for Qwen3-Reranker; the official model card says Apache-2.0. Re-check before making it a default |
| `openai/gpt-oss-120b`, `openai/gpt-oss-20b` | Open-weight chat and helper models when the customer's cloud offers them | Apache-2.0 | Optional |
| Docling layout and table models (Heron, TableFormer) | Parsing | Apache-2.0 (per model cards; verify the official `docling-project` cards in task 0.3) | Downloaded at install |
| RapidOCR models | OCR | Apache-2.0 | |
| spaCy `en_core_web_lg` | Presidio | MIT | |
| `qwen3:4b`, `qwen3:8b` (Ollama, optional) | Local chat for development | Apache-2.0 | Avoid Llama-family, Gemma-terms, CC-BY-NC and research-only models as defaults |
| Hosted models (Azure OpenAI, Bedrock, OpenAI, Anthropic, Google) | Production chat and embeddings | Provider terms | The **customer's** own contract; we never ship them |

### 3.5 Binaries shipped inside the offline bundle

The offline bundle (DESIGN §21.3) **redistributes** these files, so their licenses and the libraries bundled inside them must be checked, and their notices included in `licenses/`.

| File | Purpose | License | Notes |
|---|---|---|---|
| Standalone CPython 3.12 (python-build-standalone, the builds uv uses) | Python runtime | PSF-2.0, plus licenses of its bundled libraries (OpenSSL Apache-2.0, libffi MIT, SQLite public domain, zlib, bzip2, xz, ncurses, Tcl/Tk and others) | Each build ships a machine-readable list of the bundled libraries' licenses; `build_bundle.py` reads it and fails on anything outside §1 (for example GNU readline, which is GPL). Pick a build variant without GNU readline |
| `uv` | Installer | MIT / Apache-2.0 | |
| `caddy` | HTTPS reverse proxy | Apache-2.0 | Official static binary |
| `minisign` (verification only) | Checks the bundle signature | ISC | |
| All Python wheels | Lumen and its dependencies | As in §3.1 | Binary wheels can contain extra native libraries; the license check scans each wheel's `.dist-info/licenses` and vendored library folders (for example `torch.libs/`) |
| Model files | AI models | As in §3.4 | Pinned revisions in `MODELS.lock` |
| Ollama + model (optional chat add-on only) | Offline chat | Ollama MIT; model Apache-2.0 (`qwen3`) | Separate download |

**Not redistributed**: operating system packages (PostgreSQL, pgvector, cifs-utils and their dependencies). The customer installs them from their own package mirror. Redistributing distribution packages would pull in GPL/LGPL libraries with source-code obligations.

## 4. Automated license checking (task 0.3)

- `scripts/check_licenses.py` runs `pip-licenses --format=json` (backend) and `license-checker-rseidelsohn --json` (frontend), compares every package against the allow-list in `scripts/license_policy.yaml`, and fails CI on any package that is not allowed or has an unknown license.
- Exceptions (for example a package whose metadata is missing but whose LICENSE file is MIT) go in `license_policy.yaml` with a note and the URL checked.
- `scripts/make_notices.py` generates `THIRD_PARTY_NOTICES.md` (package, version, license, copyright, license text) and includes `_vendor/*/LICENSE` files. It runs on every release build.
- Model licenses are listed by hand in `scripts/model_licenses.yaml` and included in the notices.

## 5. Feature map: what we build vs reuse

| Feature | Reused | Built by us |
|---|---|---|
| Document parsing, OCR, tables | Docling (library) | Fallback extraction, limits, block normalization |
| Chunking | Ideas from RAGFlow (templates) | Structure-aware chunker |
| Personal-data detection | Presidio (library) | Custom patterns, scoring, review queue, policies |
| Embeddings and model calls | LiteLLM (library) | Gateway: fallbacks, profiles, test button, cost tracking |
| Vector + keyword search | pgvector, Postgres full-text | Hybrid query, RRF, filtering |
| Embeddings and reranking on the server | sentence-transformers (library), open models above | `Embedder` and `Reranker` plugins, query instructions, batching |
| Connector content fetching | Onyx MIT connectors (ported) | Base interface, file share, SQL, adapters |
| Source permission sync | — | Clean-room Confluence, Jira, SharePoint permission readers |
| Access control | Postgres row-level security | Principals, rules, filter, View as, explainer |
| Background jobs | Postgres `SKIP LOCKED` | Queue, worker, scheduler |
| Chat UI | assistant-ui, shadcn/ui, patterns from LibreChat | Citations, source panel, handover UI, consent card |
| Widget | AnythingLLM embed loader (ported) | Shadow DOM mount, sign-in, theming |
| Live tools | MCP SDK (library) | Registry, permissions, confirmation, result screening |
| Memory | — | Consent, extraction, recall (small) |
| Human handover | — | States, triggers, queue, agent console |
| Login | Authlib, PyJWT, argon2 | Sessions, OIDC group sync, SCIM, widget tokens |
| Encryption | cryptography, keyring | Data keys, providers, rotation |
| Answer quality | Ragas (library) | Harness, datasets, access leak suite, traces |
| Deployment | Caddy, systemd, PGDG packages | Install, upgrade and backup scripts |
