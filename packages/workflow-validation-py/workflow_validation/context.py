"""Explicit validation context: everything the engine may know besides the workflow itself.

The caller (API, worker, tests) builds this from its own data; the engine never reads a
database, the network or the environment, so validation stays pure and deterministic.
"""

from pydantic import BaseModel, ConfigDict


class IntegrationConnection(BaseModel):
    """A credential/connection available to the workflow's owner and the permissions granted."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    id: str
    provider: str
    permissions: frozenset[str] = frozenset()


class ValidationContext(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    connections: tuple[IntegrationConnection, ...] = ()
