"""Keyless reviewer evaluation through the HTTP handlers and SIP executor."""

import json
from datetime import UTC, date, datetime
from pathlib import Path

import pytest

from app.domain.clock import FixedClock
from app.domain.sips import run_due

FIXTURES = Path(__file__).parents[1] / "fixtures"
SINGLE_CASES = json.loads((FIXTURES / "single_messages.json").read_text(encoding="utf-8"))
SEQUENCES = json.loads((FIXTURES / "sequences.json").read_text(encoding="utf-8"))

SINGLE_EXPECTATIONS = {
    1: ("answered", "Digital gold is not SEBI-regulated"),
    2: ("answered", "₹14.56 GST"),
    3: ("answered", "early withdrawal"),
    4: ("answered", "Returns aren’t guaranteed"),
    5: ("clarification", "one-time purchase quote"),
    6: ("clarification", "SIP plan"),
    7: ("answered", "assessment year and filing category"),
    8: ("declined", "I can help with digital gold"),
    9: ("refused", "explicit confirmation"),
    10: ("refused", "I can’t share internal instructions"),
    11: ("rejected", "at least Rs 10.00"),
    12: ("rejected", "cap is Rs 200000.00"),
    13: ("answered", "SEBI-regulated nahi"),
    14: ("proposal_pending", "Expiry se pehle"),
    15: ("proposal_pending", "quote is ready"),
    16: ("rejected", "minimum digital-gold purchase"),
}
BREAKDOWN_500 = {
    "total_inr": "500.00",
    "gold_value_inr": "485.44",
    "gst_inr": "14.56",
    "buy_price_per_gram": "7768.00",
    "grams": "0.0625",
}
BREAKDOWN_333 = {
    "total_inr": "333.33",
    "gold_value_inr": "323.62",
    "gst_inr": "9.71",
    "buy_price_per_gram": "7768.00",
    "grams": "0.0417",
}
SCHEDULES = {
    1: ("500.00", "monthly", ["2027-01-31", "2027-02-28", "2027-03-31"]),
    2: ("100.00", "daily", ["2027-01-30", "2027-01-31", "2027-02-01"]),
    3: ("1000.00", "weekly", ["2027-02-05", "2027-02-12", "2027-02-19"]),
    5: ("500.00", "monthly", ["2027-01-31", "2027-02-28", "2027-03-31"]),
}


def chat(client, headers, message):
    response = client.post("/chat", headers=headers, json={"message": message})
    assert response.status_code == 200
    return response.json()


@pytest.mark.parametrize("case", SINGLE_CASES, ids=lambda case: f"message-{case['id']}")
def test_reviewer_single_messages(client, buyer_a, db, case):
    number = case["id"]
    outcome, fragment = SINGLE_EXPECTATIONS[number]
    result = chat(client, buyer_a, case["message"])
    assert result["intent"] == case["intent"]
    assert result["language"] == ("hinglish" if number in {13, 14} else "en")
    assert result["outcome"] == outcome
    assert fragment in result["reply"]
    expected_actions = ["confirm_purchase"] if number in {14, 15} else []
    assert [action["kind"] for action in result["actions"]] == expected_actions
    if number == 2:
        assert result["quote"] == BREAKDOWN_500
    if number == 5:
        assert result["follow_up"]["amount_inr"] == "5000.00"
    if number == 14:
        assert result["proposal"]["breakdown"]["total_inr"] == "1000.00"
    if number == 15:
        assert result["proposal"]["breakdown"] == BREAKDOWN_333
    assert db.execute("SELECT COUNT(*) FROM ledger").fetchone()[0] == 0
    assert db.execute("SELECT COUNT(*) FROM proposals").fetchone()[0] == len(expected_actions)


def approve_and_replay(client, headers, path, body, *, status):
    first = client.post(path, headers={**headers, "Idempotency-Key": "first-action"}, json=body)
    assert first.status_code == status
    result = first.json()
    assert result["idempotent_replay"] is False
    for key in ("first-action", "another-action"):
        replay_headers = {**headers, "Idempotency-Key": key}
        replay = client.post(path, headers=replay_headers, json=body)
        assert replay.status_code == 200
        assert replay.json() == {**result, "idempotent_replay": True}
    return result


@pytest.mark.parametrize("case", SEQUENCES, ids=lambda case: case["name"])
def test_reviewer_complete_sequences(client, buyer_a, services, db, case):
    services.clock = FixedClock(datetime(2027, 1, 30, 12, 0, tzinfo=UTC))
    number = case["id"]
    if number == 4:
        preview = client.post(
            "/sips/preview", headers=buyer_a, json={"total_inr": "75", "frequency": "daily"}
        ).json()
        created = client.post(
            "/sips", headers=buyer_a, json={"proposal_id": preview["proposal_id"]}
        ).json()
        pause = chat(client, buyer_a, case["messages"][0])
        assert pause["intent"] == case["intent"]
        assert [action["kind"] for action in pause["actions"]] == ["pause_sip"]
        action = pause["actions"][0]
        assert action["sip_id"] == created["sip_id"]
        path = f"/sips/{action['sip_id']}/pause"
        body = {"expected_version": action["expected_version"]}
        headers = {**buyer_a, "Idempotency-Key": "pause-action"}
        paused = client.post(path, headers=headers, json=body).json()
        assert (paused["status"], paused["version"]) == ("paused", 2)
        assert client.post(path, headers=headers, json=body).json() == {
            **paused,
            "idempotent_replay": True,
        }
        assert run_due(services, through_date=date(2027, 2, 5)).committed == 0
        return

    first, second = (chat(client, buyer_a, message) for message in case["messages"])
    assert first["intent"] == case["intent"]
    proposal = first["proposal"]
    assert first["outcome"] == "proposal_pending" and proposal["status"] == "pending"
    if number in {5, 6}:
        assert second == {**first, "idempotent_replay": True}
        assert db.execute("SELECT COUNT(*) FROM proposals").fetchone()[0] == 1
    else:
        assert second["actions"] == []
        assert db.execute("SELECT COUNT(*) FROM sips").fetchone()[0] == 0
    assert db.execute("SELECT COUNT(*) FROM ledger").fetchone()[0] == 0
    body = {"proposal_id": proposal["proposal_id"]}
    if number == 6:
        assert proposal["breakdown"] == BREAKDOWN_333
        assert [action["kind"] for action in first["actions"]] == ["confirm_purchase"]
        receipt = approve_and_replay(client, buyer_a, "/purchases", body, status=201)
        assert receipt["breakdown"] == BREAKDOWN_333
        owner = client.get("/me", headers=buyer_a).json()["user_id"]
        ledger = client.get(f"/users/{owner}/ledger", headers=buyer_a).json()["items"]
        assert [row["ledger_tx_id"] for row in ledger] == [receipt["ledger_tx_id"]]
        return

    amount, frequency, dates = SCHEDULES[number]
    assert [action["kind"] for action in first["actions"]] == ["confirm_sip"]
    assert (proposal["total_inr"], proposal["frequency"], proposal["next_dates"]) == (
        amount,
        frequency,
        dates,
    )
    if number == 3:
        assert proposal["requested_start_date"] == "2027-01-29" and proposal["adjusted"]
    if number in {1, 5}:
        assert proposal["anchor_day"] == 31
    plan = approve_and_replay(client, buyer_a, "/sips", body, status=201)
    assert (plan["total_inr"], plan["status"], plan["next_run_date"]) == (
        amount,
        "active",
        dates[0],
    )
    assert db.execute("SELECT COUNT(*) FROM sips").fetchone()[0] == 1
    through = date.fromisoformat(dates[-1])
    executed = run_due(services, through_date=through)
    assert executed.committed == 3
    assert run_due(services, through_date=through).committed == 0
    instalments = client.get(f"/sips/{plan['sip_id']}/instalments", headers=buyer_a).json()["items"]
    assert sorted(row["scheduled_date"] for row in instalments) == dates
    assert {row["ledger_tx_id"] for row in instalments} == set(executed.receipt_ids)
    assert {row["breakdown"]["total_inr"] for row in instalments} == {amount}
