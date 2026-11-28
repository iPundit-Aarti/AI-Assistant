# 00: Decisions and assumptions

Read this first. Everything in the other documents follows from these decisions. If one of them changes, the documents need updating before the build continues.

## 1. Decisions confirmed by the product owner

| # | Question | Decision | What it means for the build |
|---|---|---|---|
| C1 | Who runs it? | **Single organization per install** | No `tenant_id` anywhere. One database per customer. Much simpler code. |
| C2 | How is it distributed? | **Sold / shipped as closed-source** | Only permissive licenses for anything we ship, port, or clone (see [02-REUSE-AND-LICENSES.md](02-REUSE-AND-LICENSES.md)). No GPL, AGPL, LGPL, SSPL, BUSL, Elastic License, or "Commons Clause" code. |
| C3 | v1 connectors | **File uploads, website crawl, internal file servers, Confluence + Jira, SharePoint / OneDrive, SQL databases** | Six connector types plus uploads. Google Drive and others come later. |
| C4 | Production hosting | **Simple Linux VM, no Kubernetes** | systemd services + Caddy (TLS) + Postgres on the same VM for small installs. |
| C5 | Identity | **Several / customer decides** | Generic OIDC (works with Entra ID, Okta, Keycloak, ADFS, Google) + built-in local accounts. SCIM and Microsoft Graph group sync optional. LDAP in v1.1. |
| C6 | File server permissions | **Admin sets roles per folder in the portal** | No NTFS ACL reading in v1. |
| C7 | Hardware | **CPU only; hosted LLM APIs** | Chat models come from Azure OpenAI, AWS Bedrock, OpenAI, Anthropic, etc. Local Ollama is supported for development and for customers who want it, but isn't the production default. Reranking runs on CPU. |
| C8 | Size of a typical install | **Small: under 500 users, under 100k documents** | One VM is enough (8 vCPU, 32 GB RAM, 200 GB SSD). No read replicas, no partitioning, no separate vector database. |
| C9 | No Docker for local runs | **Required for local; Docker not needed anywhere** | Local run = Python + embedded Postgres. Production VM = native packages. Docker images may be offered later, but nothing depends on them. |
| C10 | Build order | **Document ingestion first, then external connectors**, then people and access, then chat | The plan's phases follow this order; ingestion works from the command line before any UI exists. |
| C11 | Style of the system | **Simple and modular, not rigid** | Swappable parts (parsers, chunkers, embedding models, rerankers, personal-data screening, connectors, AI providers) are small plugins chosen by settings (DESIGN §2.1). Optional features are switched off by default where possible. |
| C12 | AI models | **Best open-source models where they run well on CPU; hosted models for chat** | Embeddings and reranking run on the server with open models (DESIGN §12.1); a spike (task 0.4) picks the final defaults on test data. Chat uses the customer's hosted provider. |

| C13 | Servers without internet | **An offline bundle is required** | One signed file with the app, Python, all dependencies and AI models (DESIGN §21.3). OS packages for Postgres come from the customer's own package mirror (or embedded Postgres for small installs, if the spike confirms it). An optional add-on adds offline chat. |
| C14 | Cost and size | **Must be affordable for small enterprises and easy to run standalone** | Two size profiles (`small`: 4 vCPU / 16 GB; `standard`: 8 vCPU / 32 GB), no license fees, open-source embeddings and reranking on the server; running costs in DESIGN §24.1. A first VM installer arrives early (task 2.9). |

## 2. Assumptions (confirmed by the product owner on 2026-11-24)

All assumptions below were accepted. Each still lists what would change if it turns out to be wrong later.

| # | Assumption | If wrong |
|---|---|---|
| A1 | The **builders are 1 senior engineer + 2–3 junior engineers ("freshers") using coding agents**. The senior reviews every pull request touching access control, PII, or encryption. | With no senior reviewer, add an external security review before go-live (budget 1–2 weeks). |
| A2 | UI and content are **English first**. The design supports other languages (UI strings are translatable; the embedding model is multilingual), but PII detection is tuned for English. | Add spaCy models and Presidio recognizers per language; about 2–3 days per language. |
| A3 | Hosted embeddings are **acceptable but not the default**. By default, embeddings are made on the server with an open-source model (decision C12), so document text stays on the VM. Customers who want a faster first import can switch to hosted embeddings. | The first import of 100k documents on CPU may take 1–2 days (measured in task 0.4); it runs in the background and documents become searchable as they finish. |
| A4 | Production VM runs **Ubuntu 24.04 LTS**. | RHEL 9 also works; package names differ (documented in task 11.4). |
| A5 | Local development runs on **Windows 11, macOS, or Linux**, with Python 3.12. | — |
| A6 | Customers access the product through a **browser**; there are no mobile apps. The widget works in mobile browsers. | — |
| A7 | The product ships as a **Python wheel with the compiled web app inside it**. Closed-source protection is by license agreement and a license key; Python code can be decompiled. | If code protection matters, add a Nuitka (Apache-2.0) compile step later; not in v1. |
| A8 | **Live CAD/PLM tools** are reached through an MCP server or an HTTP API that the customer provides, with a service account. Per-user CAD permissions (user-delegated OAuth) come in v1.1. In v1, Lumen restricts which roles may use each tool. | If CAD data must be filtered per user in v1, move task 8.3 (user OAuth) into v1; about +1 week. |
| A9 | **Human agents** are employees of the same organization, logging in to the same product. Tickets for out-of-hours requests go by email in v1. | Ticket integrations (Jira Service Management, ServiceNow) are v1.1. |
| A10 | "Human handover after a certain time" means **offer a person after the conversation has run N minutes without being resolved**, plus the other triggers (explicit request, repeated low-confidence answers, repeated thumbs-down). N is configurable. | If it means "hand over after the bot is idle", the trigger logic in DESIGN §15 needs a small change. |
| A11 | The product name **Lumen** is a placeholder. | Rename the package before release (one find-and-replace task). |

## 3. Open questions to settle before Phase 3 (connectors)

| # | Question | Default if no answer |
|---|---|---|
| Q1 | Which Confluence and Jira editions do customers use: Cloud, Data Center, or both? | Build Cloud first; Data Center in the same phase if needed (+1 week). |
| Q2 | For SharePoint, should permissions come from SharePoint itself or from portal roles per site? | Portal roles per site first; SharePoint permission sync second (task 7.6). |
| Q3 | Which SQL databases matter most? | Postgres, MySQL/MariaDB, SQL Server (customer installs the free Microsoft ODBC driver), Oracle. |
| Q4 | Is there a preferred hosted LLM provider for the reference setup and tests? | Azure OpenAI. |

## 4. What is explicitly out of scope for v1

Multi-tenant SaaS, Kubernetes/Helm, Docker images, Google Drive, Slack/Teams channels, voice, NTFS ACL reading, LDAP sync, user-delegated OAuth for tools, ticketing integrations, a visual workflow builder, fine-tuning models, mobile apps.
