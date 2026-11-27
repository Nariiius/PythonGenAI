from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.infra.auth import load_credentials
from app.main import create_app
from app.services import AppServices, build_services


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(
        app_profile="test",
        data_dir=tmp_path / "data",
        log_path=tmp_path / "logs" / "app.jsonl",
        db_path=tmp_path / "data" / "app.sqlite3",
        secrets_dir=tmp_path / "data" / "secrets",
        demo_gold_price_inr="7768.00",
        simulate_price_outage=False,
    )


@pytest.fixture
def services(settings: Settings) -> AppServices:
    return build_services(settings)


@pytest.fixture
def app(services: AppServices):
    return create_app(services=services)


@pytest.fixture
def client(app):
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture
def credentials(services: AppServices) -> dict[str, dict[str, str]]:
    return load_credentials(services.settings.resolved_secrets_dir)


def auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def buyer_a(credentials):
    return auth(credentials["buyer_a"]["token"])


@pytest.fixture
def buyer_b(credentials):
    return auth(credentials["buyer_b"]["token"])


@pytest.fixture
def operator(credentials):
    return auth(credentials["operator"]["token"])


@pytest.fixture
def db(services: AppServices):
    conn = sqlite3.connect(services.settings.resolved_db_path)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
    finally:
        conn.close()
