# ADR-013: External integrations

- **Status:** Proposed (not implemented)
- **Phase:** 4 – Execution Engine
- **Priority:** High
- **Depends on:** ADR-012
- **Gate:** Previous ADR must be READY with all acceptance tests passing before this one starts.

## Decision

Provide a connector framework with OAuth 2.0 (PKCE where supported), encrypted credentials, refresh and revocation; Gmail first (read-only), then Slack and Google Calendar.

## Context

Workflows need external data; credentials are high-value targets.

## Alternatives considered

- Store tokens plaintext: rejected.
- Service-account-only access: rejected for user data.

## Consequences

- + Reusable connector contract.
- - OAuth app review requirements for Google scopes.

## Scope (requirements)

- Connector interface; OAuth authorization code flow with PKCE.
- Encryption at rest; refresh; revocation; status monitoring.
- Minimum scopes; normalized errors; mock connectors.
- Gmail MVP: connect, fetch permitted unread messages, metadata, content, handle expired credentials, disconnect. No sending.

## Acceptance tests

- [ ] OAuth state validation; CSRF protection; token encryption.
- [ ] Refresh; revocation; expired credentials; permission denial; mock integration.

## Security considerations

- Never store plaintext access or refresh tokens.

## Implementation notes

_To be completed after implementation._

## Test results

_To be completed after implementation (actual command output summary, not assumptions)._

## Known limitations

_To be completed after implementation._

## Completion record

- Commit hash: _pending_
- Result: _READY / BLOCKED_
