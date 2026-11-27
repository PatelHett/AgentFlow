import datetime as dt
import uuid

from pydantic import BaseModel, ConfigDict, Field, SecretStr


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
    # ADR-033: whose connection this is. The owner's email is shown to Admins and Owners only.
    mine: bool = False
    owner_email: str | None = None
    last_checked_at: dt.datetime | None
    created_at: dt.datetime


class GoogleAppSave(BaseModel):
    """Configure the organization's Google OAuth app. ``client_secret`` is write-only and is
    required the first time; leave it out later to keep the saved one. No cross-field validators:
    a failed validator echoes the whole input (the secret) in the 422 body."""

    model_config = ConfigDict(extra="forbid")

    client_id: str = Field(min_length=1, max_length=300)
    client_secret: SecretStr | None = Field(default=None, max_length=500)
    public_base_url: str = Field(min_length=1, max_length=500)


class GoogleAppStatus(BaseModel):
    """What every member may learn: whether people can connect Gmail. The secret never appears,
    only whether one is saved. ``client_id`` and the setup values are shown to Admins and Owners."""

    configured: bool
    source: str  # "organization" | "environment" | "none"
    can_manage: bool
    has_secret: bool
    client_id: str | None = None
    public_base_url: str | None = None
    redirect_uri: str | None = None
    updated_at: dt.datetime | None = None
