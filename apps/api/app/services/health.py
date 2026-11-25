from app.schemas.health import HealthResponse


class HealthService:
    """Business logic for liveness reporting; knows nothing about HTTP."""

    def __init__(self, service_name: str, version: str) -> None:
        self._service_name = service_name
        self._version = version

    def check(self) -> HealthResponse:
        return HealthResponse(status="ok", service=self._service_name, version=self._version)
