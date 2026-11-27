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
    assert len(rows) == 4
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
