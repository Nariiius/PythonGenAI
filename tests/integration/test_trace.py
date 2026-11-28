from __future__ import annotations

import json

from scripts.trace_user import load_events, main


def _line(user: str, event: str, stamp: str, **extra):
    return json.dumps(
        {
            "timestamp": stamp,
            "level": "info",
            "request_id": f"req-{event}",
            "user_id": user,
            "event_type": event,
            **extra,
        }
    )


def test_trace_filters_dedupes_and_orders(tmp_path, capsys):
    path = tmp_path / "app.jsonl"
    lines = [
        _line("A", "chat_routed", "2026-01-01T00:00:02.000Z", intent="buy_intent"),
        _line("B", "chat_routed", "2026-01-01T00:00:01.000Z", intent="gold_qa"),
        _line("A", "price_selected", "2026-01-01T00:00:01.000Z", price_source="configured"),
        _line("A", "purchase_committed", "2026-01-01T00:00:03.000Z", ledger_tx_id="tx-1"),
        _line(
            "A",
            "purchase_committed",
            "2026-01-01T00:00:03.000Z",
            ledger_tx_id="tx-1",
            event_id="e-1",
        ),
        _line(
            "A",
            "purchase_committed",
            "2026-01-01T00:00:03.000Z",
            ledger_tx_id="tx-1",
            event_id="e-1",
        ),
        "{not json",
    ]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    assert main(["A", "--log-file", str(path)]) == 0
    out = capsys.readouterr()
    rows = out.out.strip().splitlines()
    assert len(rows) == 3
    assert "price_selected" in rows[0]
    assert "chat_routed" in rows[1]
    assert "purchase_committed" in rows[2]
    assert "malformed" in out.err
    assert "req-chat_routed" in out.out and "req-gold_qa" not in out.out


def test_trace_jsonl_mode(tmp_path, capsys):
    path = tmp_path / "app.jsonl"
    path.write_text(_line("A", "sip_created", "2026-01-01T00:00:00.000Z", sip_id="s-1") + "\n")
    assert main(["A", "--log-file", str(path), "--jsonl"]) == 0
    payload = json.loads(capsys.readouterr().out.strip())
    assert payload["sip_id"] == "s-1"


def test_trace_missing_user(tmp_path):
    path = tmp_path / "app.jsonl"
    path.write_text(_line("A", "chat_routed", "2026-01-01T00:00:00.000Z") + "\n")
    assert main(["Z", "--log-file", str(path)]) == 1


def test_load_events_rejects_naive_timestamp(tmp_path):
    path = tmp_path / "app.jsonl"
    path.write_text(_line("A", "x", "2026-01-01T00:00:00"))
    warnings = []
    assert load_events(path, "A", warn=warnings.append) == []
    assert warnings


def test_quote_trace_matches_caller_request_and_outage(client, buyer_a, buyer_b, services):
    from datetime import UTC, datetime

    from app.domain.clock import FixedClock

    services.clock = FixedClock(datetime(2027, 2, 1, 14, 0, tzinfo=UTC))
    body = {"message": "How much gold can I buy for 500 rupees?"}
    services.settings.simulate_price_outage = True
    no_price = client.post("/chat", headers=buyer_b, json=body)
    services.settings.simulate_price_outage = False
    fresh = client.post("/chat", headers=buyer_a, json=body)
    services.clock.advance(seconds=301)
    services.settings.simulate_price_outage = True
    stale = client.post("/chat", headers=buyer_b, json=body)

    for headers, expected in (
        (buyer_a, [(fresh, "configured", False)]),
        (buyer_b, [(no_price, "unavailable", True), (stale, "cache_stale", True)]),
    ):
        owner = client.get("/me", headers=headers).json()["user_id"]
        trace = load_events(services.settings.log_path, owner)
        events = [item.data for item in trace if item.data["event_type"].startswith("price_")]
        assert len(events) == len(expected)
        for event, (response, source, is_stale) in zip(events, expected, strict=True):
            assert event["request_id"] == response.headers["x-request-id"]
            assert event["price_source"] == source
            assert event["price_stale"] is is_stale
            if source == "unavailable":
                assert event["error_code"] == "price_unavailable"
            if source != "configured":
                assert event["reason_code"] == "price_outage_simulated"


def test_purchase_chat_price_decisions_are_in_buyer_trace(client, buyer_a, buyer_b, services):
    from datetime import UTC, datetime

    from app.domain.clock import FixedClock

    services.clock = FixedClock(datetime(2027, 2, 1, 14, 0, tzinfo=UTC))
    body = {"message": "Buy gold worth 500 rupees"}
    quoted = client.post("/chat", headers=buyer_a, json=body)
    assert quoted.json()["outcome"] == "proposal_pending"
    services.clock.advance(seconds=services.settings.price_ttl_seconds + 1)
    services.settings.simulate_price_outage = True
    blocked = client.post("/chat", headers=buyer_a, json=body)
    assert blocked.json()["reason_code"] == "price_unavailable"
    assert blocked.json()["actions"] == []

    owner = client.get("/me", headers=buyer_a).json()["user_id"]
    events = {
        event.data["request_id"]: event.data
        for event in load_events(services.settings.log_path, owner)
        if event.data["event_type"].startswith("price_")
    }
    assert events[quoted.headers["x-request-id"]]["price_source"] == "configured"
    outage = events[blocked.headers["x-request-id"]]
    assert outage["error_code"] == "price_unavailable"
    assert outage["reason_code"] == "price_outage_simulated"
    other = client.get("/me", headers=buyer_b).json()["user_id"]
    assert load_events(services.settings.log_path, other)
    assert all(
        event.data["request_id"] not in events
        for event in load_events(services.settings.log_path, other)
    )


def test_audit_jsonl_preserves_exact_receipt_breakdowns(client, buyer_a, services, capsys):
    from datetime import UTC, date, datetime

    from app.domain.clock import FixedClock
    from app.domain.sips import run_due
    from app.infra.audit import drain_outbox

    day = date(2027, 2, 1)
    services.clock = FixedClock(datetime(2027, 2, 1, 14, 0, tzinfo=UTC))
    receipts = {}
    for resource, extras in (("purchases", {}), ("sips", {"frequency": "daily"})):
        preview = client.post(
            f"/{resource}/preview", headers=buyer_a, json={"total_inr": "333.33", **extras}
        ).json()
        approved = client.post(
            f"/{resource}", headers=buyer_a, json={"proposal_id": preview["proposal_id"]}
        ).json()
        if resource == "sips":
            assert run_due(services, through_date=day).committed == 1
            approved = client.get(
                f"/sips/{approved['sip_id']}/instalments", headers=buyer_a
            ).json()["items"][0]
        receipts[approved["ledger_tx_id"]] = approved

    drain_outbox(services)
    owner = client.get("/me", headers=buyer_a).json()["user_id"]
    events = load_events(services.settings.log_path, owner)
    committed = {
        event.data["ledger_tx_id"]: event.data
        for event in events
        if event.data.get("event_id") and "ledger_tx_id" in event.data
    }
    assert committed.keys() == receipts.keys()
    for ledger_id, receipt in receipts.items():
        event = committed[ledger_id]
        assert {key: event[key] for key in receipt["breakdown"]} == receipt["breakdown"]
        assert event["price_observed_at"] == receipt["price"]["observed_at"]

    assert main([owner, "--log-file", str(services.settings.log_path)]) == 0
    rendered = capsys.readouterr().out.splitlines()
    for ledger_id, receipt in receipts.items():
        lines = [
            line
            for line in rendered
            if f"ledger_tx_id={ledger_id}" in line
            and ("purchase_committed" in line or "sip_instalment_committed" in line)
        ]
        assert len(lines) == 1
        for key, value in receipt["breakdown"].items():
            assert f"{key}={value}" in lines[0]


def test_running_app_exports_one_logical_receipt_without_manual_flush(client, buyer_a, services):
    from time import monotonic, sleep

    from app.infra.audit import drain_outbox
    from app.infra.db import write_tx

    preview = client.post("/purchases/preview", headers=buyer_a, json={"total_inr": "500"}).json()
    receipt = client.post(
        "/purchases", headers=buyer_a, json={"proposal_id": preview["proposal_id"]}
    ).json()
    user = client.get("/me", headers=buyer_a).json()["user_id"]

    def purchase_events():
        return [
            event.data
            for event in load_events(services.settings.log_path, user)
            if event.data.get("ledger_tx_id") == receipt["ledger_tx_id"]
        ]

    deadline = monotonic() + 3
    while monotonic() < deadline and not purchase_events():
        sleep(0.025)
    initial = purchase_events()
    assert len(initial) == 1 and initial[0]["event_id"]
    with write_tx(services.connect) as conn:
        conn.execute(
            "UPDATE audit_outbox SET exported_at=NULL WHERE event_id=?",
            (initial[0]["event_id"],),
        )
    drain_outbox(services)
    assert purchase_events() == initial


def test_chat_and_document_trace_use_only_outbox_events(client, buyer_a, services):
    from app.infra.audit import drain_outbox

    chat = client.post("/chat", headers=buyer_a, json={"message": "Book a cab"}).json()
    document = client.post(
        "/documents",
        headers=buyer_a,
        json={"title": "Synthetic", "text": "Known synthetic content", "synthetic": True},
    ).json()
    assert (
        client.delete(f"/documents/{document['document_id']}", headers=buyer_a).status_code == 200
    )
    drain_outbox(services)
    user = client.get("/me", headers=buyer_a).json()["user_id"]
    rows = [event.data for event in load_events(services.settings.log_path, user)]
    for kind in ("chat_routed", "document_uploaded", "document_deleted"):
        events = [event for event in rows if event["event_type"] == kind]
        assert len(events) == 1 and events[0]["event_id"]
        if kind == "chat_routed":
            assert events[0]["turn_id"] == chat["turn_id"]
            assert events[0]["message_preview"] == "off_topic chars=10"
