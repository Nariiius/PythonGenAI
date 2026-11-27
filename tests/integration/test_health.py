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
