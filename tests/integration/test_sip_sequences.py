from datetime import UTC, date, datetime

from app.domain.clock import FixedClock
from app.domain.sips import run_due


def _preview(client, buyer, *, frequency="monthly", **fields):
    return client.post(
        "/sips/preview",
        headers=buyer,
        json={"total_inr": "100.00", "frequency": frequency, **fields},
    )


def test_daily_sip_runs_each_due_date_and_no_more(client, buyer_a, services):
    services.clock = FixedClock(datetime(2027, 1, 30, 12, 0, tzinfo=UTC))
    proposal = _preview(client, buyer_a, frequency="daily")
    created = client.post(
        "/sips", headers=buyer_a, json={"proposal_id": proposal.json()["proposal_id"]}
    )
    summary = run_due(services, through_date=date(2027, 2, 1))
    assert created.status_code == 201
    assert summary.committed == 3
    assert run_due(services, through_date=date(2027, 2, 1)).committed == 0


def test_weekly_past_start_is_adjusted_to_next_eligible_slot(client, buyer_a, services):
    services.clock = FixedClock(datetime(2027, 1, 30, 12, 0, tzinfo=UTC))
    response = _preview(client, buyer_a, frequency="weekly", start_date="2027-01-29")
    assert response.status_code == 201
    assert response.json()["adjusted"] is True
    assert response.json()["requested_start_date"] == "2027-01-29"
    assert response.json()["start_date"] == "2027-02-05"


def test_repeated_sip_confirmation_returns_the_same_sip(client, buyer_a, services):
    services.clock = FixedClock(datetime(2027, 1, 30, 12, 0, tzinfo=UTC))
    proposal = _preview(client, buyer_a, frequency="daily")
    body = {"proposal_id": proposal.json()["proposal_id"]}
    headers = {**buyer_a, "Idempotency-Key": "same-sip-confirm"}
    first = client.post("/sips", headers=headers, json=body)
    retry = client.post("/sips", headers=headers, json=body)
    assert first.status_code == 201
    assert retry.status_code == 200
    assert retry.json()["sip_id"] == first.json()["sip_id"]
    assert retry.json()["idempotent_replay"] is True
    conn = services.connect()
    try:
        assert conn.execute("SELECT COUNT(*) FROM sips").fetchone()[0] == 1
    finally:
        conn.close()


def test_sip_approval_replays_original_state_across_keys(client, buyer_a, services):
    services.clock = FixedClock(datetime(2027, 1, 30, 12, 0, tzinfo=UTC))
    proposal = _preview(client, buyer_a, frequency="daily")
    body = {"proposal_id": proposal.json()["proposal_id"]}
    original = {**buyer_a, "Idempotency-Key": "original-sip-approval"}
    first = client.post("/sips", headers=original, json=body)
    assert first.status_code == 201
    expected = first.json()
    sip_path = f"/sips/{expected['sip_id']}"
    services.clock.advance(seconds=30)
    paused = client.post(sip_path + "/pause", headers=buyer_a, json={"expected_version": 1})
    assert paused.status_code == 200
    for headers in [buyer_a, original, {**buyer_a, "Idempotency-Key": "another-sip-approval"}]:
        retry = client.post("/sips", headers=headers, json=body)
        assert retry.status_code == 200
        assert retry.json() == {**expected, "idempotent_replay": True}
    current = client.get(sip_path, headers=buyer_a).json()
    assert current["version"] == 2
    assert current["status"] == "paused"


def test_sip_start_date_requires_a_calendar_date_string(client, buyer_a, services):
    services.clock = FixedClock(datetime(2028, 2, 1, 12, 0, tzinfo=UTC))
    assert _preview(client, buyer_a, start_date="2028-02-29").status_code == 201
    for invalid in ("2027-02-29", "2028-02-1", "2028-02-29T00:00:00Z", 1835395200):
        response = _preview(client, buyer_a, start_date=invalid)
        assert response.status_code == 422
        assert "start_date" in response.json()["error"]["details"]["fields"]
