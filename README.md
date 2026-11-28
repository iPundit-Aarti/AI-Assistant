# Lumen: knowledge assistant platform (design package)

This folder holds the complete design for building **Lumen** (placeholder name): a chat assistant that answers employees' questions from company documents, with role-based access, personal-data protection, human handover, live tool access (CAD and other systems) and an embeddable widget. It installs on a single Linux VM (online, or from a signed offline bundle for servers without internet access), runs on a laptop without Docker, has no license fees, and costs about $130–210 a month in the cloud for a small company (DESIGN §24.1).

There is no code here yet. These documents are written so a small team, including junior developers, can build the whole product with coding agents.

## Read in this order

| # | Document | What it's for | Who reads it |
|---|---|---|---|
| 1 | [docs/00-DECISIONS-AND-ASSUMPTIONS.md](docs/00-DECISIONS-AND-ASSUMPTIONS.md) | What was decided, what was assumed, what's out of scope | Everyone, first |
| 2 | [docs/01-DESIGN.md](docs/01-DESIGN.md) | How the system works: architecture, database, access control, ingestion, connectors, search, chat, memory, handover, widget, UX, security, deployment | Developers and agents |
| 3 | [docs/02-REUSE-AND-LICENSES.md](docs/02-REUSE-AND-LICENSES.md) | Every library and project we use, port or study, its license, and the rules that keep a closed-source product clear of license conflicts | Developers, agents, legal |
| 4 | [docs/03-IMPLEMENTATION-PLAN.md](docs/03-IMPLEMENTATION-PLAN.md) | 74 ordered tasks in 13 phases (ingestion first; first VM install and offline bundle in phase 2), each with what to read, what to build, how to check it, and its dependencies, plus timeline and milestones | Developers and agents |
| 5 | [docs/04-UX-CHECKLIST.md](docs/04-UX-CHECKLIST.md) | The visual and usability rules every screen must pass | Frontend developers, reviewers |
| 6 | [AGENTS.md](AGENTS.md) | Rules a coding agent must follow on every task | Agents (and the developers who supervise them) |
| 7 | [docs/PROGRESS.md](docs/PROGRESS.md) | Where the build stands | Everyone |

## How to start building

1. Put these files in a new Git repository.
2. Settle the open questions in `00-DECISIONS-AND-ASSUMPTIONS.md` §3, or accept the defaults.
3. Give your coding agent the **standard prompt** from `03-IMPLEMENTATION-PLAN.md` with task **0.1**.
4. Continue task by task. The developer runs every task's **Check** steps personally before merging.

## The product in one picture

```
 Browser (chat, portal, agent console)   Host web app with <lumen-chat> widget
                     \                       /
                      Caddy (HTTPS) on one Linux VM
                                |
                lumen-api  ←→  PostgreSQL 16 + pgvector  ←→  lumen-worker
                    |                                          |
        AI models (Azure, Bedrock, OpenAI, Ollama…)     Sources: file shares, Confluence,
        Live tools (CAD via MCP / HTTP)                 Jira, SharePoint, SQL, websites
```
