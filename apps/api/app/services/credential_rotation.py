"""Re-seal stored integration credentials under the primary encryption key (ADR-013).

Key rotation is otherwise lazy (a row moves to the new key only when its tokens refresh), so an
old key could not be removed safely. Run this after adding a new primary key; once it reports
nothing failed and nothing left on the old key, the old key can be deleted from configuration.
"""

import logging
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from agentflow_integrations import CredentialCipher, CredentialError, SealedCredentials
from app.models import IntegrationConnection

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class RotationReport:
    resealed: int
    already_current: int
    failed: int  # could not be decrypted with any configured key: reconnect these accounts


def reencrypt_connections(session: Session, cipher: CredentialCipher) -> RotationReport:
    """Seal every connection's credentials with the active key. Commits as it goes.

    Not organization-scoped on purpose: this is an operator maintenance task, run from the CLI.
    Rows without credentials (revoked) are ignored. Secrets are never logged.
    """
    resealed = current = failed = 0
    rows = session.scalars(
        select(IntegrationConnection)
        .where(IntegrationConnection.encrypted_credentials != b"")
        .order_by(IntegrationConnection.id)
    ).all()
    for row in rows:
        if row.encryption_key_id == cipher.active_key_id:
            current += 1
            continue
        try:
            tokens = cipher.unseal(
                SealedCredentials(bytes(row.encrypted_credentials), row.encryption_key_id)
            )
        except CredentialError:
            failed += 1
            logger.warning("connection %s cannot be decrypted with a configured key", row.id)
            continue
        sealed = cipher.seal(tokens)
        row.encrypted_credentials = sealed.ciphertext
        row.encryption_key_id = sealed.key_id
        session.commit()
        resealed += 1
    return RotationReport(resealed=resealed, already_current=current, failed=failed)
