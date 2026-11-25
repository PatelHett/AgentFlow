"""The connector contract every external provider implements.

A connector is stateless: it is handed the tokens for each call and never stores them. Token
storage, encryption, refresh scheduling and status bookkeeping belong to the caller (the API's
connection service), so a connector is easy to test with a mock transport.
"""

import datetime as dt
from abc import ABC, abstractmethod
from dataclasses import dataclass

from agentflow_integrations.tokens import TokenSet


@dataclass(frozen=True)
class ConnectedAccount:
    """The result of a completed authorization: who connected and with which tokens."""

    external_account_id: str
    tokens: TokenSet


class Connector(ABC):
    provider: str
    scopes: tuple[str, ...]  # the minimum scopes this connector needs: never request more

    @abstractmethod
    def authorization_url(self, *, state: str, code_challenge: str) -> str:
        """The URL to send the user to; carries the state and the PKCE S256 challenge."""

    @abstractmethod
    def exchange_code(self, *, code: str, code_verifier: str, now: dt.datetime) -> ConnectedAccount:
        """Trade the authorization code (plus PKCE verifier) for tokens and identify the account."""

    @abstractmethod
    def refresh(self, tokens: TokenSet, now: dt.datetime) -> TokenSet:
        """Obtain a new access token. Raises ConnectorError(AUTH_EXPIRED) if that is impossible."""

    @abstractmethod
    def revoke(self, tokens: TokenSet) -> None:
        """Revoke the grant at the provider."""

    @abstractmethod
    def check(self, tokens: TokenSet) -> None:
        """Cheap authenticated call proving the tokens still work; raises ConnectorError if not."""
