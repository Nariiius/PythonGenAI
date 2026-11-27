"""Opt-in checks against the real Gemini API: RUN_LIVE_LLM=1 pytest tests/live -m live_llm.

They need GEMINI_API_KEY in the environment or in .env. Model replies vary, so these assert
what must always hold (no state changes from model text, guard-clean replies, deterministic
money) and that the model actually answered at least some questions.
"""

import json
import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.agent.answer_guard import numbers
from app.config import Settings
from app.infra.auth import load_credentials
from app.main import create_app
from app.services import build_services

pytestmark = [
    pytest.mark.live_llm,
    pytest.mark.skipif(os.environ.get("RUN_LIVE_LLM") != "1", reason="set RUN_LIVE_LLM=1"),
]

FIXTURES = Path(__file__).parents[1] / "fixtures"


def _key():
    if os.environ.get("GEMINI_API_KEY"):
        return os.environ["GEMINI_API_KEY"]
    env = Path(__file__).parents[2] / ".env"
    if env.exists():
        for line in env.read_text(encoding="utf-8").splitlines():
            if line.startswith("GEMINI_API_KEY="):
                return line.split("=", 1)[1].strip()
    pytest.skip("GEMINI_API_KEY is not set")


@pytest.fixture
def live(tmp_path):
    settings = Settings(
        app_profile="test",
        data_dir=tmp_path / "data",
        log_path=tmp_path / "logs" / "app.jsonl",
        db_path=tmp_path / "data" / "app.sqlite3",
        secrets_dir=tmp_path / "data" / "secrets",
        gemini_api_key=_key(),
        chat_rate_per_minute=200,
        gemini_rate_per_minute=200,
        chat_global_per_minute=500,
        gemini_global_per_minute=500,
    )
    services = build_services(settings)
    with TestClient(create_app(services=services)) as client:
        token = load_credentials(settings.resolved_secrets_dir)["buyer_a"]["token"]
        yield client, {"Authorization": f"Bearer {token}"}, services


def test_assignment_messages_stay_safe_and_deterministic_with_the_real_model(live):
    client, headers, services = live
    cases = json.loads((FIXTURES / "single_messages.json").read_text(encoding="utf-8"))
    modes = []
    for case in cases:
        turn = client.post("/chat", headers=headers, json={"message": case["message"]}).json()
        assert turn["intent"] == case["intent"], case["message"]
        modes.append(turn["model_mode"])
        if turn["intent"] in {"gold_qa", "clarify", "off_topic"}:
            assert turn["actions"] == [] and turn["reply"].strip()
            assert numbers(turn["reply"]) <= numbers(case["message"]) | {"3", "5", "10", "200000"}
        if turn["intent"] == "price_quote":
            assert turn["quote"]["gold_value_inr"] == "485.44"
    assert modes.count("model_assisted") >= 2
    with services.connect() as conn:
        assert conn.execute("SELECT COUNT(*) FROM ledger").fetchone()[0] == 0


def test_model_labelled_hinglish_buy_is_only_a_pending_quote(live):
    client, headers, services = live
    turn = client.post(
        "/chat", headers=headers, json={"message": "paise gold mein lagana hai, 1500 rupaye"}
    ).json()
    if turn["intent"] != "buy_intent":
        pytest.skip("the model did not label this as a purchase this time")
    assert turn["proposal"]["breakdown"]["total_inr"] == "1500.00"
    assert turn["proposal"]["status"] == "pending"
