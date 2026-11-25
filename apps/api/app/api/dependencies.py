from functools import lru_cache
from typing import Annotated

from fastapi import Depends

from app.core.config import Settings
from app.services.health import HealthService


@lru_cache
def get_settings() -> Settings:
    return Settings()


def get_health_service(settings: Annotated[Settings, Depends(get_settings)]) -> HealthService:
    return HealthService(service_name=settings.service_name, version=settings.service_version)
