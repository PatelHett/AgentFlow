# AgentFlow: project overview

A one-page briefing for someone new to the project: what it is, what exists today, what does not, and where help is useful.

## What it is

AgentFlow is a platform where a company describes a business process as a **workflow** (a graph of steps), lets **AI agents** do the judgement-heavy steps within strict limits, and runs the result reliably, on demand or on a schedule. A typical example: _"Every weekday at 9 AM, read my 5 newest unread emails, summarize them, and flag the urgent ones."_

Design rules that shape everything:

- **Workflow execution is deterministic and durable.** Temporal runs the graph, retries, timers and recovery. An AI model never decides the control flow.
- **AI reasoning is bounded.** Agents run inside a LangGraph runtime with iteration, time and tool-call limits. They can only call registered, permission-checked tools.
- **Nothing is trusted by default.** Email, web pages and tool output are treated as data, never as instructions. Sensitive actions need a human approval. Tenants (organizations) are isolated in the database and in the API.
- **No live credentials exist and none are needed.** Everything runs in Docker on one machine, with a mock LLM, a fake Gmail for tests, a mock billing provider and a local AWS emulator.

## Architecture in one picture

```
Next.js web app ──► FastAPI API ──► PostgreSQL (source of truth)
 (editor, login)     │   │          Redis (cache, reserved)
                     │   └────────► Temporal ◄── Worker (runs workflows)
                     │                              ├─ agent runtime (LangGraph)
                     │                              ├─ tool registry (permissions, SSRF guard)
                     │                              └─ connectors (Gmail read-only)
                     └─ shared packages: workflow schema, validation engine, LLM providers,
                        workflow generator, integrations, execution contract
```

Stack: Next.js + TypeScript + React Flow, Python + FastAPI + SQLAlchemy + Alembic, Temporal, LangGraph, PostgreSQL, Redis, Docker Compose. Each piece was built as one **ADR** (architecture decision record) in `docs/adr/`, in order, with tests, a code review and a written record.

## What is built (ADR status)

| Area                      | ADRs    | What it gives you                                                                                                                                       |
| ------------------------- | ------- | ------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Foundation                | 001–004 | Monorepo, Docker stack (Postgres, Redis, Temporal), tenant-isolated database, login with roles (Owner, Admin, Editor, Viewer), invitations              |
| Workflow Studio           | 005–007 | Versioned workflow graph (JSON Schema, Python models, TypeScript types), visual drag-and-drop editor, deterministic validation engine                   |
| AI                        | 008–010 | Provider-independent LLM layer (OpenAI and mock), natural-language workflow generator (proposal only), bounded agent runtime                            |
| Execution                 | 011–013 | Durable execution on Temporal, tool registry (SSRF-safe HTTP, email search and summarize, calendar), Gmail connector with OAuth, PKCE, encrypted tokens |
| Automation and operations | 015–017 | Cron schedules with time zones and daylight saving, live execution history and cost tracking, usage quotas and billing with signed webhooks             |
| Local AWS                 | (extra) | A local AWS emulator (S3, Secrets Manager, SNS, SES) and database backups to local S3, guarded so it can never touch real AWS by accident               |

In progress or pending: **ADR-014** human approvals (being built), **ADR-018** Docker-only production setup. **ADR-019 to 032** (reusable node catalog, configurable agents, web search, local model, control flow, delegation, memory, evaluator, webhooks, templates, export and import, untrusted-content policy, execution timeline) are built and marked "Implemented (pending approval)" in `docs/adr/README.md`, awaiting review. Bundles carry no memory and no delegates (those reference organization-scoped ids); an Agent's Evaluator is exported as a bundle key like its main Agent.

## What you can do today

Start it: `make up`, then `make db-seed` for demo users and data.

- Web app on `localhost:3000` (login, workflow list, visual editor), API docs on `localhost:8000/docs`, Temporal UI on `localhost:8233`.
- Log in through the API with the dev login `dev:owner@agentflow.dev` (also admin, editor, viewer).
- Create, edit, validate and save workflows in the editor; start, cancel and inspect executions; schedule them; read usage and cost.
- Run the target use case **end to end with fakes**: manual trigger, then `email.search` (5 newest unread from a mock mailbox), then `email.summarize` (mock LLM), ending in a completed execution that holds the summaries.

## Gmail: what is and is not possible

- Possible: connect a Gmail account (read-only), read the **N newest messages** or the **N newest unread messages**, open one message.
- Not included: sending, deleting, searching, paging through all mail.
- Not yet proven: a real mailbox has never been read, because no Google credentials exist. It needs a free Google OAuth client (runbook in `docs/architecture/integrations.md`). A devx Workspace admin may restrict third-party apps.

## Quality evidence

At the last full check of the merged code: about 817 Python tests (including real Postgres and real Temporal tests, a worker-restart test and a concurrency race test), 87 frontend tests, a Playwright end-to-end test, 54 Docker infrastructure tests, strict type checking, linting, 11 import-boundary rules, and a database migration check that compares the models with the migrations. Every ADR was reviewed by two independent review passes (standards and spec).

## Known gaps (honest list)

- Scheduled runs are counted in usage but not **refused** at a quota limit.
- LLM tokens spent inside tool steps (for example email summarize) are not yet counted toward usage and billing.
- Scheduled runs carry no trace id for correlation.
- Review findings on earlier ADRs (for example the schema package's weak TypeScript round-trip test, error translation in the OpenAI provider) are listed but not yet fixed.
- The web app has no screens yet for connecting a mailbox, configuring agents, approvals or the execution timeline.
- The worker only runs workflows with the built-in node types; approvals (ADR-014) are not merged yet.
- Nothing has been pushed to a Git remote; all work is on local branches.

## Roadmap

1. Finish ADR-014 (approvals) and ADR-018 (Docker-only production hardening, CI definition, backups, runbooks).
2. Review and approve the Agent platform (ADR-019 to 032), built in groups: node catalog and configurable agents; web search (self-hosted SearXNG), safe web fetching, local model (Ollama), untrusted-content policy; control flow (branch, parallel, bounded loops) with an execution timeline; delegation, memory, evaluator; webhooks, templates, export and import.
3. Deferred ideas: MCP integration, social-media, data-analysis, document, meeting and developer agents.

## Where review or help is most useful

- **Security review** of the tool registry (SSRF guard), OAuth flow, webhook design, and the proposed rule that keeps private data away from tools that can send data out (ADR-031).
- **Real Gmail test** with a Google OAuth client, once one exists.
- **Product review** of the planned agent configuration page and execution timeline.
- **Deployment review** of the Docker-only production plan (ADR-018).

Start reading at `README.md`, then `docs/architecture/overview.md`, `GLOSSARY.md` (the project's vocabulary) and `docs/adr/README.md` (every decision, in order).
