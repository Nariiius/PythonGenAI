"""Demo-only X-Demo-User access: buyers without a token, never the operator."""

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.infra.auth import BUYER_A_ID, BUYER_B_ID
from app.main import create_app
from app.services import build_services


def build_client(tmp_path, *, open_access):
    settings = Settings(
        app_profile="test",
        data_dir=tmp_path / "data",
        log_path=tmp_path / "logs" / "app.jsonl",
        db_path=tmp_path / "data" / "app.sqlite3",
        secrets_dir=tmp_path / "data" / "secrets",
        open_demo_access=open_access,
    )
    return TestClient(create_app(services=build_services(settings)))


@pytest.fixture
def open_client(tmp_path):
    with build_client(tmp_path, open_access=True) as client:
        yield client


def as_user(name):
    return {"X-Demo-User": name}


def test_header_is_ignored_unless_the_flag_is_on(tmp_path):
    with build_client(tmp_path, open_access=False) as client:
        response = client.get("/me", headers=as_user("buyer_a"))
    assert response.status_code == 401


def test_open_mode_names_the_buyer_without_a_token(open_client):
    assert open_client.get("/me", headers=as_user("buyer_a")).json()["user_id"] == BUYER_A_ID
    assert open_client.get("/me", headers=as_user("buyer_b")).json()["user_id"] == BUYER_B_ID


@pytest.mark.parametrize("name", ["operator", "buyer_c", "", " ", BUYER_A_ID])
def test_open_mode_rejects_operator_and_unknown_names(open_client, name):
    assert open_client.get("/me", headers=as_user(name)).status_code == 401


def test_open_mode_never_reaches_operator_routes(open_client):
    response = open_client.post(
        "/operator/write-pause",
        headers={**as_user("buyer_a"), "Idempotency-Key": "open-pause"},
        json={"paused": True},
    )
    assert response.status_code == 403


def test_an_invalid_token_is_not_rescued_by_the_header(open_client):
    headers = {**as_user("buyer_a"), "Authorization": "Bearer not-a-real-token"}
    assert open_client.get("/me", headers=headers).status_code == 401


def test_tokens_still_work_beside_open_mode(open_client, tmp_path):
    from app.infra.auth import load_credentials

    token = load_credentials(tmp_path / "data" / "secrets")["buyer_a"]["token"]
    response = open_client.get("/me", headers={"Authorization": f"Bearer {token}"})
    assert response.json()["user_id"] == BUYER_A_ID


def test_open_mode_keeps_buyers_isolated_and_the_flow_working(open_client):
    quote = open_client.post(
        "/chat", headers=as_user("buyer_a"), json={"message": "Buy gold worth 500 rupees"}
    ).json()
    receipt = open_client.post(
        "/purchases",
        headers={**as_user("buyer_a"), "Idempotency-Key": "open-buy"},
        json={"proposal_id": quote["proposal"]["proposal_id"]},
    )
    assert receipt.status_code == 201
    mine = open_client.get(f"/users/{BUYER_A_ID}/ledger", headers=as_user("buyer_a")).json()
    assert len(mine["items"]) == 1
    stolen = open_client.get(f"/users/{BUYER_A_ID}/ledger", headers=as_user("buyer_b"))
    assert stolen.status_code in {403, 404}
    other = open_client.post(
        "/purchases",
        headers={**as_user("buyer_b"), "Idempotency-Key": "open-buy-b"},
        json={"proposal_id": quote["proposal"]["proposal_id"]},
    )
    assert other.status_code in {403, 404}


@pytest.mark.parametrize(("open_access", "mode"), [(True, "open_demo"), (False, "token")])
def test_startup_log_states_the_access_mode(tmp_path, open_access, mode):
    import json

    with build_client(tmp_path, open_access=open_access):
        pass
    events = [
        json.loads(line) for line in (tmp_path / "logs" / "app.jsonl").read_text().splitlines()
    ]
    started = [event for event in events if event["event_type"] == "app_started"]
    assert [event["access_mode"] for event in started] == [mode]
