from __future__ import annotations

import datetime as dt
import uuid
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, SecretStr, StringConstraints

# Mirrors app.models.enums.LLMProviderType (schemas sit below models in the layer contract).
LLMProviderType = Literal["openai_compatible", "openai", "ollama", "mock"]
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
ModelName = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9._:/-]{1,100}$")]
# Deliberately no cross-field (model-level) validators here: FastAPI echoes the whole input of a
# failed model validator in its 422 body, which would include the write-only API key. Cross-field
# rules live in the service and raise fixed messages instead.


class LLMProviderCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: Name
    type: LLMProviderType
    base_url: Annotated[str, StringConstraints(max_length=500)] | None = None
    default_model: ModelName | None = None
    api_key: SecretStr | None = None  # write-only: accepted here, never returned
    is_default: bool = False
    enabled: bool = True


class LLMProviderUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: Name | None = None
    base_url: Annotated[str, StringConstraints(max_length=500)] | None = None
    default_model: ModelName | None = None
    api_key: SecretStr | None = None  # replaces the stored key; omit to keep it
    clear_api_key: bool = False
    is_default: bool | None = None
    enabled: bool | None = None


class LLMProviderResponse(BaseModel):
    """Everything about a provider except its key: only whether one is saved."""

    id: uuid.UUID
    name: str
    type: LLMProviderType
    base_url: str | None
    default_model: str | None
    has_key: bool
    is_default: bool
    enabled: bool
    created_by_id: uuid.UUID
    updated_by_id: uuid.UUID | None
    created_at: dt.datetime
    updated_at: dt.datetime


class ProviderPreset(BaseModel):
    id: str
    label: str
    type: LLMProviderType
    base_url: str | None
    default_model: str | None
    needs_key: bool
    note: str = Field(default="")


class ProviderTestResult(BaseModel):
    ok: bool
    model: str | None = None
    latency_ms: int | None = None
    error: str | None = None
