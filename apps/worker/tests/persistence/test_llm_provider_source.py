"""ADR-023: the worker reads the organization's enabled LLM providers from Postgres and decrypts
their keys in memory (real migrated schema; the cipher is the ADR-013 one)."""

import uuid

import pytest
from cryptography.fernet import Fernet
from pg_fixtures import engine, throwaway_database  # noqa: F401
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session

from agentflow_integrations import CredentialCipher
from agentflow_llm import ProviderType
from worker.llm_wiring import PostgresOrganizationProviderSource


def _user(session: Session) -> uuid.UUID:
    return session.execute(  # type: ignore[no-any-return]
        text("insert into users (email, display_name) values (:e, 'U') returning id"),
        {"e": f"{uuid.uuid4().hex}@example.com"},
    ).scalar_one()


def _org(session: Session) -> uuid.UUID:
    slug = f"org-{uuid.uuid4().hex[:12]}"
    return session.execute(  # type: ignore[no-any-return]
        text("insert into organizations (name, slug) values (:s, :s) returning id"), {"s": slug}
    ).scalar_one()


def _insert(
    session: Session,
    org: uuid.UUID,
    user: uuid.UUID,
    cipher: CredentialCipher,
    name: str,
    *,
    enabled: bool = True,
    default: bool = False,
) -> None:
    sealed = cipher.encrypt_text(f"key-for-{name}")
    session.execute(
        text(
            "insert into llm_provider_configs (organization_id, name, type, base_url, "
            "default_model, encrypted_api_key, encryption_key_id, is_default, enabled, "
            "created_by_id) values (:o, :n, 'openai_compatible', 'https://router.example/v1', "
            "'m', :k, :kid, :d, :e, :u)"
        ),
        {
            "o": org,
            "n": name,
            "k": sealed.ciphertext,
            "kid": sealed.key_id,
            "d": default,
            "e": enabled,
            "u": user,
        },
    )


def test_enabled_providers_of_the_organization_are_loaded_with_decrypted_keys(
    engine: Engine,  # noqa: F811
) -> None:
    cipher = CredentialCipher.from_setting(f"k1:{Fernet.generate_key().decode()}")
    with Session(engine) as session:
        user, org, other = _user(session), _org(session), _org(session)
        _insert(session, org, user, cipher, "Groq", default=True)
        _insert(session, org, user, cipher, "Off", enabled=False)
        _insert(session, other, user, cipher, "Foreign")
        session.commit()

    specs = PostgresOrganizationProviderSource(engine, cipher).enabled_providers(org)

    assert [(s.name, s.is_default, s.type) for s in specs] == [
        ("Groq", True, ProviderType.OPENAI_COMPATIBLE)
    ]
    assert specs[0].api_key is not None
    assert specs[0].api_key.get_secret_value() == "key-for-Groq"
    assert "key-for-Groq" not in repr(specs[0])


def test_a_provider_whose_key_cannot_be_decrypted_is_skipped(engine: Engine) -> None:  # noqa: F811
    writer = CredentialCipher.from_setting(f"old:{Fernet.generate_key().decode()}")
    reader = CredentialCipher.from_setting(f"new:{Fernet.generate_key().decode()}")
    with Session(engine) as session:
        user, org = _user(session), _org(session)
        _insert(session, org, user, writer, "Unreadable")
        session.commit()

    assert PostgresOrganizationProviderSource(engine, reader).enabled_providers(org) == []
