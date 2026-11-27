from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app


def test_liveness(tmp_path):
    settings = Settings(
        app_profile="test",
        data_dir=tmp_path / "data",
        log_path=tmp_path / "logs" / "app.jsonl",
        db_path=tmp_path / "data" / "app.sqlite3",
        secrets_dir=tmp_path / "data" / "secrets",
    )
    app = create_app(settings)
    with TestClient(app) as client:
        response = client.get("/healthz")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_readiness_tracks_required_storage_and_ignores_optional_model(client, services, monkeypatch):
    from app.infra import objects

    class Store:
        healthy = False
        calls = 0

        def health(self):
            self.calls += 1
            return self.healthy

    class UnavailableModel:
        def generate(self, **kwargs):
            raise AssertionError("Readiness must not probe the model.")

    now = 100.0
    monkeypatch.setattr(objects, "monotonic", lambda: now)
    store = Store()
    services.objects = store
    services.text_generator = UnavailableModel()
    unavailable = client.get("/readyz")
    assert unavailable.status_code == 503
    assert "Document storage" in unavailable.json()["error"]["message"]
    assert client.get("/readyz").status_code == 503 and store.calls == 1
    assert client.get("/healthz").status_code == 200

    store.healthy = True
    now += 1.1
    assert client.get("/readyz").status_code == 200 and store.calls == 2
