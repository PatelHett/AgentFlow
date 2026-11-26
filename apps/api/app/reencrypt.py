"""CLI: re-seal all integration credentials under the primary key (`make db-reencrypt`).

Reads AGENTFLOW_DATABASE_URL and AGENTFLOW_ENCRYPTION_KEYS. Prints counts only, never secrets.
"""

import sys

from agentflow_integrations import CredentialCipher
from app.core.config import Settings
from app.core.database import make_engine, make_session_factory
from app.services.credential_rotation import reencrypt_connections


def main() -> int:
    settings = Settings()
    if not settings.database_url or settings.encryption_keys is None:
        print("AGENTFLOW_DATABASE_URL and AGENTFLOW_ENCRYPTION_KEYS must be set.")
        return 2
    cipher = CredentialCipher.from_setting(settings.encryption_keys.get_secret_value())
    with make_session_factory(make_engine(settings.database_url))() as session:
        report = reencrypt_connections(session, cipher)
    print(
        f"re-sealed {report.resealed}, already on primary key {report.already_current}, "
        f"failed {report.failed}"
    )
    return 1 if report.failed else 0


if __name__ == "__main__":
    sys.exit(main())
