from datetime import UTC, date, datetime

import pytest

from app.domain.clock import FixedClock
from app.domain.sips import run_due
from app.infra.db import write_tx
from app.infra.maintenance import sweep_expired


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


@pytest.mark.parametrize("legacy_record", [False, True])
def test_keyed_sip_preview_replays_after_expiry_and_gc(client, buyer_a, services, db, legacy_record):
    services.clock = FixedClock(datetime(2027, 1, 30, 12, 0, tzinfo=UTC))
    headers = {**buyer_a, "Idempotency-Key": "same-sip-preview"}
    preview = _preview(client, headers, frequency="daily")
    payload = preview.json()
    approval = {"proposal_id": payload["proposal_id"]}
    first = client.post("/sips", headers=buyer_a, json=approval)
    assert first.status_code == 201

    if legacy_record:
        with write_tx(services.connect) as conn:
            conn.execute(
                """UPDATE idempotency_records SET expires_at=?,scope_kind=NULL,scope_id=NULL
                   WHERE operation='sip.preview'""",
                (payload["expires_at"],),
            )
    services.clock.advance(seconds=services.settings.sip_proposal_ttl_seconds + 1)
    assert sweep_expired(services)["has_more"] is False

    replay = _preview(client, headers, frequency="daily")
    assert replay.status_code == 200
    assert replay.json() == {**payload, "idempotent_replay": True}
    assert _preview(client, headers, frequency="weekly").status_code == 409
    retried = client.post("/sips", headers=buyer_a, json=approval)
    assert retried.status_code == 200
    assert retried.json() == {**first.json(), "idempotent_replay": True}
    assert db.execute("SELECT COUNT(*) FROM sips").fetchone()[0] == 1


def test_keyless_sip_preview_can_be_renewed_after_expiry(client, buyer_a, services):
    services.clock = FixedClock(datetime(2027, 1, 30, 12, 0, tzinfo=UTC))
    before = _preview(client, buyer_a).json()
    services.clock.advance(seconds=services.settings.sip_proposal_ttl_seconds + 1)
    assert sweep_expired(services)["replays_expired"] == 1
    after = _preview(client, buyer_a)
    assert after.status_code == 201
    assert after.json()["proposal_id"] != before["proposal_id"]
    denied = client.post(
        "/sips", headers=buyer_a, json={"proposal_id": before["proposal_id"]}
    )
    assert (denied.status_code, denied.json()["error"]["code"]) == (409, "proposal_expired")


def test_sip_start_date_requires_a_calendar_date_string(client, buyer_a, services):
    services.clock = FixedClock(datetime(2028, 2, 1, 12, 0, tzinfo=UTC))
    assert _preview(client, buyer_a, start_date="2028-02-29").status_code == 201
    for invalid in ("2027-02-29", "2028-02-1", "2028-02-29T00:00:00Z", 1835395200):
        response = _preview(client, buyer_a, start_date=invalid)
        assert response.status_code == 422
        assert "start_date" in response.json()["error"]["details"]["fields"]
