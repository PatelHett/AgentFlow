# Architecture Decision Records

AgentFlow is built ADR-by-ADR. **Never implement the next ADR while the current one has failing acceptance tests**, and wait for explicit approval before unlocking the next.

Key rule: Temporal owns durable execution; LangGraph handles reasoning inside agent steps. An LLM is never the scheduler and never executes arbitrary code.

| ADR | Feature | Phase | Priority | Status |
| --- | --- | --- | --- | --- |
| [001](ADR-001-monorepo-and-project-structure.md) | Monorepo and project architecture | 1 – Foundation | Critical | Implemented (pending approval) |
| [002](ADR-002-docker-development-infrastructure.md) | Docker development infrastructure | 1 – Foundation | Critical | Implemented (pending approval) |
| [003](ADR-003-database-architecture.md) | Database architecture | 1 – Foundation | Critical | Implemented (pending approval) |
| [004](ADR-004-authentication-and-authorization.md) | Authentication and authorization | 1 – Foundation | Critical | Implemented (pending approval) |
| [005](ADR-005-workflow-data-model.md) | Workflow data model | 2 – Workflow Studio | Critical | Implemented (pending approval) |
| [006](ADR-006-visual-workflow-editor.md) | Visual workflow editor | 2 – Workflow Studio | Critical | Implemented (pending approval) |
| [007](ADR-007-workflow-validation-engine.md) | Workflow validation engine | 2 – Workflow Studio | Critical | Implemented (pending approval) |
| [008](ADR-008-llm-provider-abstraction.md) | LLM provider abstraction | 3 – AI Intelligence | Critical | Implemented (pending approval) |
| [009](ADR-009-natural-language-workflow-generator.md) | Natural-language workflow generator | 3 – AI Intelligence | Critical | Implemented (pending approval) |
| [010](ADR-010-ai-agent-runtime.md) | AI agent runtime | 3 – AI Intelligence | Critical | Implemented (pending approval) |
| [011](ADR-011-durable-workflow-execution.md) | Durable workflow execution | 4 – Execution Engine | Critical | Implemented (pending approval) |
| [012](ADR-012-tool-registry-and-permissions.md) | Tool registry and permissions | 4 – Execution Engine | Critical | Implemented (pending approval) |
| [013](ADR-013-external-integrations.md) | External integrations | 4 – Execution Engine | High | Implemented (pending approval) |
| [014](ADR-014-human-approval-system.md) | Human approval system | 5 – Safety and Automation | Critical | Implemented (pending approval) |
| [015](ADR-015-workflow-scheduling.md) | Workflow scheduling | 5 – Safety and Automation | High | Implemented (pending approval) |
| [016](ADR-016-execution-logs-and-observability.md) | Execution logs and observability | 5 – Safety and Automation | High | Implemented (pending approval) |
| [017](ADR-017-usage-limits-and-billing.md) | Usage limits and billing | 6 – Product Completion | Medium | Implemented (pending approval) |
| [018](ADR-018-production-security-and-deployment.md) | Production security and deployment | 6 – Product Completion | Critical | Proposed |

## Per-ADR workflow

1. Read the ADR and inspect the repository.
2. Plan files and tests.
3. Implement only the current ADR.
4. Run tests, type checks, lint and build.
5. Review every acceptance criterion and security implications.
6. Commit on `feature/adr-NNN-*`, merge to `develop` after acceptance.
7. Fill in Implementation notes, Test results, Known limitations and the completion record.
8. Wait for approval before the next ADR.

## Template

See [TEMPLATE.md](TEMPLATE.md).
