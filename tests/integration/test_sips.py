from datetime import UTC, date, datetime
from decimal import Decimal

import pytest

from app.domain.clock import FixedClock
from app.domain.sips import execute_slot, run_due


def test_monthly_day_31_sip_executes_each_due_slot_once(client, buyer_a, services):
    services.clock = FixedClock(datetime(2027, 1, 30, 12, 0, tzinfo=UTC))
    preview = client.post(
        "/sips/preview",
        headers={**buyer_a, "Idempotency-Key": "sip-preview-31"},
        json={"total_inr": "500.00", "frequency": "monthly", "anchor_day": 31},
    )
    assert preview.status_code == 201
    proposal = preview.json()
    assert proposal["next_dates"] == ["2027-01-31", "2027-02-28", "2027-03-31"]

    confirmed = client.post(
        "/sips",
        headers={**buyer_a, "Idempotency-Key": "sip-confirm-31"},
        json={"proposal_id": proposal["proposal_id"]},
    )
    assert confirmed.status_code == 201
    sip_id = confirmed.json()["sip_id"]

    summary = run_due(services, through_date=date(2027, 3, 31))
    assert summary.attempted == summary.committed == 3
    assert summary.replayed == summary.skipped == summary.blocked == 0
    assert summary.has_more is False

    conn = services.connect()
    try:
        dates = [
            row["scheduled_date"]
            for row in conn.execute(
                "SELECT scheduled_date FROM ledger WHERE sip_id=? ORDER BY scheduled_date",
                (sip_id,),
            )
        ]
    finally:
        conn.close()
    assert dates == ["2027-01-31", "2027-02-28", "2027-03-31"]
    assert run_due(services, through_date=date(2027, 3, 31)).committed == 0

    path = f"/sips/{sip_id}"
    pause = client.post(f"{path}/pause", headers=buyer_a, json={"expected_version": 1})
    assert pause.status_code == 200
    resume = client.post(f"{path}/resume", headers=buyer_a, json={"expected_version": 2})
    assert resume.status_code == 200
    assert resume.json()["next_run_date"] == "2027-04-30"
    next_run = run_due(services, through_date=date(2027, 4, 30), limit=5)
    assert (next_run.attempted, next_run.committed, next_run.replayed) == (1, 1, 0)
    assert next_run.has_more is False


@pytest.mark.parametrize(("rewound_to", "replays"), [("2027-01-30", 1), ("2027-01-31", 0)])
def test_due_runner_recovers_a_legacy_cursor(client, buyer_a, services, db, rewound_to, replays):
    services.clock = FixedClock(datetime(2027, 1, 30, 12, tzinfo=UTC))
    preview = client.post(
        "/sips/preview", headers=buyer_a, json={"total_inr": "100.00", "frequency": "daily"}
    )
    assert preview.status_code == 201
    created = client.post(
        "/sips", headers=buyer_a, json={"proposal_id": preview.json()["proposal_id"]}
    )
    assert created.status_code == 201
    sip_id = created.json()["sip_id"]
    path = f"/sips/{sip_id}"
    assert run_due(services, through_date=date(2027, 1, 30)).committed == 1
    assert client.post(f"{path}/pause", headers=buyer_a, json={"expected_version": 1}).status_code == 200
    services.clock.advance(days=2)
    assert client.post(f"{path}/resume", headers=buyer_a, json={"expected_version": 2}).status_code == 200
    assert run_due(services, through_date=date(2027, 2, 3)).committed == 2

    db.execute("UPDATE sips SET next_run_date=? WHERE sip_id=?", (rewound_to, sip_id))
    db.commit()
    result = run_due(services, through_date=date(2027, 2, 4), limit=5)
    assert (result.attempted, result.replayed, result.skipped, result.committed) == (
        2, replays, 1 - replays, 1
    )
    assert result.has_more is False
    receipts = client.get(f"{path}/instalments", headers=buyer_a).json()["items"]
    assert sorted(row["scheduled_date"] for row in receipts) == [
        "2027-01-30", "2027-02-02", "2027-02-03", "2027-02-04",
    ]


def test_sip_lifecycle_uses_versions_and_rejects_cross_owner(client, buyer_a, buyer_b, services):
    services.clock = FixedClock(datetime(2027, 1, 30, 12, 0, tzinfo=UTC))
    preview = client.post(
        "/sips/preview",
        headers=buyer_a,
        json={"total_inr": "50.00", "frequency": "monthly", "anchor_day": 31},
    )
    confirmed = client.post(
        "/sips", headers=buyer_a, json={"proposal_id": preview.json()["proposal_id"]}
    )
    sip_id = confirmed.json()["sip_id"]

    hidden = client.get(f"/sips/{sip_id}", headers=buyer_b)
    assert hidden.status_code == 404

    paused = client.post(f"/sips/{sip_id}/pause", headers=buyer_a, json={"expected_version": 1})
    assert paused.status_code == 200
    assert paused.json()["status"] == "paused"
    assert paused.json()["version"] == 2

    services.clock.advance(days=2)
    resumed = client.post(
        f"/sips/{sip_id}/resume",
        headers={**buyer_a, "Idempotency-Key": "resume-2"},
        json={"expected_version": 2},
    )
    assert resumed.status_code == 200
    assert resumed.json()["status"] == "active"
    assert resumed.json()["next_run_date"] == "2027-02-28"

    stale = client.post(f"/sips/{sip_id}/cancel", headers=buyer_a, json={"expected_version": 2})
    assert stale.status_code == 409
    assert stale.json()["error"]["code"] == "sip_version_conflict"

    cancelled = client.post(f"/sips/{sip_id}/cancel", headers=buyer_a, json={"expected_version": 3})
    assert cancelled.status_code == 200
    assert cancelled.json()["status"] == "cancelled"
    assert cancelled.json()["next_run_date"] is None


def test_direct_slot_replay_returns_original_receipt(services, credentials):
    from app.domain.idempotency import build_intent
    from app.domain.sips import confirm_sip, preview_sip
    from app.domain.types import Caller, Frequency, SipRequest

    services.clock = FixedClock(datetime(2027, 1, 30, 12, 0, tzinfo=UTC))
    conn = services.connect()
    try:
        user = conn.execute("SELECT * FROM users WHERE role='buyer' LIMIT 1").fetchone()
    finally:
        conn.close()
    caller = Caller(user["user_id"], user["tenant_id"], user["role"])
    preview_intent = build_intent(
        caller,
        "sip.preview",
        "direct-preview",
        {"amount": "10.00"},
        "unused",
        secret=services.secret,
    )
    preview, _ = preview_sip(
        services,
        caller,
        SipRequest(Decimal("10.00"), Frequency.DAILY),
        preview_intent,
        request_id="test",
    )
    confirm_intent = build_intent(
        caller,
        "sip.confirm",
        "direct-confirm",
        {"proposal_id": preview["proposal_id"]},
        "unused",
        secret=services.secret,
    )
    confirmed, _ = confirm_sip(
        services, caller, preview["proposal_id"], confirm_intent, request_id="test"
    )
    day = date(2027, 1, 30)
    first = execute_slot(services, confirmed["sip_id"], day)
    repeated = execute_slot(services, confirmed["sip_id"], day)
    assert first.status == "committed"
    assert repeated.status == "replayed"
    assert repeated.receipt.ledger_tx_id == first.receipt.ledger_tx_id


def test_due_batch_skips_plan_blocked_by_cap_but_stops_for_outage(client, buyer_a, services):
    services.clock = FixedClock(datetime(2027, 1, 30, 12, 0, tzinfo=UTC))
    plans = []
    for total, start in [("1000", "2027-01-30"), ("30", "2027-01-31")]:
        preview = client.post(
            "/sips/preview", headers=buyer_a,
            json={"total_inr": total, "frequency": "daily", "start_date": start},
        ).json()
        created = client.post("/sips", headers=buyer_a, json={"proposal_id": preview["proposal_id"]})
        assert created.status_code == 201
        plans.append(created.json())
    services.settings.max_purchase_inr = Decimal("500.00")
    through = date(2027, 1, 31)
    first = run_due(services, through_date=through)
    assert (first.blocked, first.committed, first.reason_code) == (1, 1, "amount_above_maximum")
    assert run_due(services, through_date=through).committed == 0
    ledger = client.get(f"/sips/{plans[1]['sip_id']}/instalments", headers=buyer_a).json()
    assert [item["ledger_tx_id"] for item in ledger["items"]] == list(first.receipt_ids)
    blocked = client.get(f"/sips/{plans[0]['sip_id']}", headers=buyer_a).json()
    assert blocked["next_run_date"] == "2027-01-30"

    services.settings.simulate_price_outage = True
    services.clock.advance(seconds=300)
    stopped = run_due(services, through_date=date(2027, 2, 3))
    assert (stopped.attempted, stopped.blocked, stopped.committed) == (2, 2, 0)
    assert stopped.reason_code == "price_unavailable"
