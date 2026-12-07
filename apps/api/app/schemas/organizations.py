import datetime as dt
import uuid
from typing import Literal

from pydantic import BaseModel, Field


class OrganizationCreate(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    slug: str = Field(pattern=r"^[a-z0-9][a-z0-9-]{1,98}$")


class OrganizationResponse(BaseModel):
    id: uuid.UUID
    name: str
    slug: str


class MemberResponse(BaseModel):
    user_id: uuid.UUID
    email: str
    display_name: str
    role: str
    joined_at: dt.datetime


class RoleChange(BaseModel):
    role: Literal["owner", "admin", "editor", "viewer"]


class InvitationCreate(BaseModel):
    email: str = Field(min_length=3, max_length=320, pattern=r"^[^@\s]+@[^@\s]+$")
    # An invitation can never grant Owner: ownership is handed over by an existing Owner.
    role: Literal["admin", "editor", "viewer"]


class InvitationResponse(BaseModel):
    """An invitation as listed. It never contains the token or its hash."""

    id: uuid.UUID
    email: str
    role: str
    expires_at: dt.datetime


class InvitationCreated(InvitationResponse):
    """Returned once, at creation: the only time the plaintext token exists server-side."""

    token: str


class InvitationAccept(BaseModel):
    token: str = Field(min_length=1, max_length=512)


class InvitationAccepted(BaseModel):
    organization_id: uuid.UUID
    role: str
