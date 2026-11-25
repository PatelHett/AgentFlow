from fastapi.testclient import TestClient

from app.main import create_app


def test_health_returns_200_with_status_ok() -> None:
    client = TestClient(create_app())

    response = client.get("/health")

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["service"] == "agentflow-api"
    assert isinstance(body["version"], str) and body["version"]
