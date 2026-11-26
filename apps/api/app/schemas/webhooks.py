import datetime as dt
import uuid

from pydantic import BaseModel, Field

ROTATION_OVERLAP_DEFAULT_SECONDS = 24 * 3600
ROTATION_OVERLAP_MAX_SECONDS = 7 * 24 * 3600


class WebhookCreate(BaseModel):
    workflow_id: uuid.UUID
    name: str = Field(min_length=1, max_length=100)
    workflow_version_id: uuid.UUID | None = None  # None: the latest version at each delivery
    rate_limit_per_minute: int = Field(default=60, ge=1, le=600)


class WebhookRotate(BaseModel):
    """``overlap_seconds = 0`` revokes the old secret at once (use it after a leak)."""

    overlap_seconds: int = Field(
        default=ROTATION_OVERLAP_DEFAULT_SECONDS, ge=0, le=ROTATION_OVERLAP_MAX_SECONDS
    )


class WebhookResponse(BaseModel):
    """What a webhook looks like on every read: never any secret material."""

    id: uuid.UUID
    workflow_id: uuid.UUID
    workflow_version_id: uuid.UUID | None
    name: str
    public_id: str
    url: str
    enabled: bool
    rate_limit_per_minute: int
    previous_valid_until: dt.datetime | None
    last_delivery_at: dt.datetime | None
    created_at: dt.datetime
    rotated_at: dt.datetime | None


class WebhookWithSecret(WebhookResponse):
    """Returned once, by create and rotate. The secret cannot be retrieved again."""

    secret: str


class DeliveryAccepted(BaseModel):
    execution_id: uuid.UUID
    status: str
