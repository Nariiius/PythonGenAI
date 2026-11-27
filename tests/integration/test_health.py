from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app


def test_liveness():
    app = create_app(Settings(app_profile="test"))
    with TestClient(app) as client:
        response = client.get("/healthz")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}
