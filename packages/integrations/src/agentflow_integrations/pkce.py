"""PKCE (RFC 7636, S256) and `state` generation for the OAuth authorization-code flow."""

import base64
import hashlib
import secrets
from dataclasses import dataclass


@dataclass(frozen=True)
class Pkce:
    verifier: str
    challenge: str


def code_challenge(verifier: str) -> str:
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).decode().rstrip("=")


def generate_pkce() -> Pkce:
    verifier = secrets.token_urlsafe(64)  # 86 characters, within RFC 7636's 43..128
    return Pkce(verifier=verifier, challenge=code_challenge(verifier))


def generate_state() -> str:
    """An unguessable CSRF token; the server stores only its hash and checks it on callback."""
    return secrets.token_urlsafe(32)
