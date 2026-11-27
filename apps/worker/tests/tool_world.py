"""A real-Postgres world (two organizations, one user, connections, a tool runner) shared by the
tool persistence tests."""

import datetime as dt
import uuid

from cryptography.fernet import Fernet
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session

from agentflow_integrations import CredentialCipher, MockMailConnector, TokenSet
from agentflow_tools import (
    BuiltinDependencies,
    ToolRunner,
    default_tool_registry,
)
from worker.tool_adapters import (
    PostgresAuditSink,
    PostgresConnectionResolver,
    PostgresIdempotencyStore,
    PostgresToolPermissions,
)

NOW = dt.datetime(2030, 6, 1, tzinfo=dt.UTC)


class World:
    def __init__(self, engine: Engine) -> None:
        self.engine = engine
        self.cipher = CredentialCipher({"k1": Fernet.generate_key()})
        with Session(engine) as session:
            tag = uuid.uuid4().hex[:12]

            def org(name: str) -> uuid.UUID:
                return uuid.UUID(
                    str(
                        session.execute(
                            text(
                                "insert into organizations (name, slug) "
                                "values (:s, :s) returning id"
                            ),
                            {"s": f"{name}-{tag}"},
                        ).scalar_one()
                    )
                )

            self.org_a, self.org_b = org("a"), org("b")
            self.user = session.execute(
                text("insert into users (email, display_name) values (:e, 'U') returning id"),
                {"e": f"u-{tag}@example.com"},
            ).scalar_one()
            for member_org in (self.org_a, self.org_b):
                session.execute(
                    text(
                        "insert into organization_members (organization_id, user_id, role) "
                        "values (:o, :u, 'editor')"
                    ),
                    {"o": member_org, "u": self.user},
                )
            session.commit()

    def grant(self, org: uuid.UUID, tool: str) -> None:
        with self.engine.begin() as conn:
            conn.execute(
                text(
                    "insert into organization_tool_grants "
                    "(organization_id, tool_name, granted_by_id) "
                    "values (:o, :t, :u)"
                ),
                {"o": org, "t": tool, "u": self.user},
            )

    def connection(
        self,
        org: uuid.UUID,
        *,
        provider: str = "mock",
        status: str = "active",
        expires: dt.datetime = dt.datetime(2099, 1, 1, tzinfo=dt.UTC),
    ) -> uuid.UUID:
        sealed = self.cipher.seal(TokenSet("access-1", "refresh-1", expires))
        with self.engine.begin() as conn:
            return uuid.UUID(
                str(
                    conn.execute(
                        text(
                            "insert into integration_connections "
                            "(organization_id, connected_by_id, provider, "
                            "external_account_id, status, encrypted_credentials, "
                            "encryption_key_id) "
                            "values (:o, :u, :p, :a, :s, :c, :k) returning id"
                        ),
                        {
                            "o": org,
                            "u": self.user,
                            "p": provider,
                            "a": uuid.uuid4().hex,
                            "s": status,
                            "c": sealed.ciphertext,
                            "k": sealed.key_id,
                        },
                    ).scalar_one()
                )
            )

    def runner(self, mail: MockMailConnector | None = None) -> ToolRunner:
        mail = mail or MockMailConnector(newest_first=True)
        return ToolRunner(
            default_tool_registry(BuiltinDependencies()),
            PostgresToolPermissions(self.engine),
            PostgresAuditSink(self.engine),
            idempotency=PostgresIdempotencyStore(self.engine),
            connections=PostgresConnectionResolver(
                self.engine, self.cipher, {"mock": mail}, clock=lambda: NOW
            ),
        )

    def audit_rows(self, org: uuid.UUID) -> list[dict[str, object]]:
        with self.engine.connect() as conn:
            rows = conn.execute(
                text(
                    "select action, actor_type, resource_type, details from audit_logs "
                    "where organization_id = :o order by created_at, id"
                ),
                {"o": org},
            ).all()
        return [dict(r._mapping) for r in rows]
