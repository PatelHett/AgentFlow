"""Encryption of credentials at rest (Fernet: AES-128-CBC + HMAC-SHA256).

Keys come from configuration as `key_id:fernet_key` pairs separated by commas. The first pair is
the active key used for new ciphertext; the rest stay available for decrypting older rows, which
is how keys rotate. The key id is stored beside the ciphertext (`encryption_key_id`).
"""

import datetime as dt
import json
from dataclasses import dataclass

from cryptography.fernet import Fernet, InvalidToken

from agentflow_integrations.errors import CredentialError
from agentflow_integrations.tokens import TokenSet


@dataclass(frozen=True)
class SealedCredentials:
    ciphertext: bytes
    key_id: str


class CredentialCipher:
    def __init__(self, keys: dict[str, bytes]) -> None:
        if not keys:
            raise CredentialError("no encryption key configured")
        try:
            self._fernets = {key_id: Fernet(key) for key_id, key in keys.items()}
        except (ValueError, TypeError):
            raise CredentialError("encryption key is not a valid Fernet key") from None
        self.active_key_id = next(iter(keys))

    @classmethod
    def from_setting(cls, raw: str) -> "CredentialCipher":
        keys: dict[str, bytes] = {}
        for item in (part.strip() for part in raw.split(",")):
            if not item:
                continue
            key_id, sep, key = item.partition(":")
            if not sep or not key_id or not key:
                raise CredentialError("encryption keys must look like key_id:fernet_key")
            keys[key_id] = key.encode()
        return cls(keys)

    def encrypt_text(self, text: str) -> SealedCredentials:
        """Encrypt a short secret string (used for PKCE verifiers)."""
        return SealedCredentials(
            self._fernets[self.active_key_id].encrypt(text.encode()), self.active_key_id
        )

    def decrypt_text(self, sealed: SealedCredentials) -> str:
        fernet = self._fernets.get(sealed.key_id)
        if fernet is None:
            raise CredentialError("credentials were sealed with an unknown key id")
        try:
            return fernet.decrypt(sealed.ciphertext).decode()
        except (InvalidToken, ValueError):
            raise CredentialError("credentials could not be decrypted") from None

    def seal(self, tokens: TokenSet) -> SealedCredentials:
        payload = json.dumps(
            {
                "access_token": tokens.access_token,
                "refresh_token": tokens.refresh_token,
                "expires_at": tokens.expires_at.isoformat(),
                "scopes": list(tokens.scopes),
            }
        )
        return self.encrypt_text(payload)

    def unseal(self, sealed: SealedCredentials) -> TokenSet:
        try:
            data = json.loads(self.decrypt_text(sealed))
            return TokenSet(
                access_token=data["access_token"],
                refresh_token=data["refresh_token"],
                expires_at=dt.datetime.fromisoformat(data["expires_at"]),
                scopes=tuple(data["scopes"]),
            )
        except (ValueError, KeyError, TypeError):
            raise CredentialError("credentials could not be decrypted") from None
