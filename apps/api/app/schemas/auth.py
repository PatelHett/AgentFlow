import uuid

from pydantic import BaseModel, Field


class LoginRequest(BaseModel):
    credential: str = Field(min_length=1, max_length=4096)


class RefreshRequest(BaseModel):
    refresh_token: str = Field(min_length=1, max_length=512)


class TokenResponse(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"  # noqa: S105 - the OAuth token type, not a secret
    expires_in: int


class MembershipResponse(BaseModel):
    organization_id: uuid.UUID
    organization_name: str
    role: str


class MeResponse(BaseModel):
    user_id: uuid.UUID
    email: str
    display_name: str
    memberships: list[MembershipResponse]
