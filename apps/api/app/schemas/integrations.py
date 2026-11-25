import datetime as dt
import uuid

from pydantic import BaseModel


class AuthorizationStart(BaseModel):
    authorization_url: str


class ConnectionResponse(BaseModel):
    """A connection as the API shows it. Credentials and key ids are never part of this."""

    id: uuid.UUID
    provider: str
    external_account_id: str
    status: str
    scopes: list[str]
    connected_by_id: uuid.UUID
    last_checked_at: dt.datetime | None
    created_at: dt.datetime
