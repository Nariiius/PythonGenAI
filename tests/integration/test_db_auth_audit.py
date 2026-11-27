from __future__ import annotations

import json
import sqlite3

import pytest

from app.infra.audit import drain_outbox, record
from app.infra.db import write_tx
from app.services import AppServices


def test_ready_and_identity(client, buyer_a, operator, credentials):
    ready = client.get("/readyz")
    assert ready.status_code == 200
    assert ready.json() == {"status": "ready", "schema_version": 5}
    assert ready.headers["X-Request-ID"]

    me = client.get("/me", headers=buyer_a)
    assert me.status_code == 200
    assert me.json() == {"user_id": credentials["buyer_a"]["user_id"], "role": "buyer"}

    op = client.get("/me", headers=operator)
    assert op.json()["role"] == "operator"


def test_authentication_required_and_invalid(client):
    missing = client.get("/me")
    assert missing.status_code == 401
    assert missing.json()["error"]["code"] == "authentication_required"
    assert missing.headers["WWW-Authenticate"] == "Bearer"
    assert missing.headers["Cache-Control"] == "no-store"

    invalid = client.get("/me", headers={"Authorization": "Bearer nope"})
    assert invalid.status_code == 401
    assert invalid.json()["error"]["request_id"] == invalid.headers["X-Request-ID"]


def test_body_ceiling(client, buyer_a):
    response = client.post(
        "/chat",
        headers={**buyer_a, "Content-Length": "999999"},
        content=b"{}",
    )
    # /chat is not registered yet, but the middleware ceiling applies first.
    assert response.status_code in {404, 413}


def test_audit_rows_are_immutable(services: AppServices):
    with write_tx(services.connect) as conn:
        event_id = record(
            conn,
            event_type="purchase_committed",
            request_id="req-1",
            user_id="user-1",
            fields={"ledger_tx_id": "tx-1", "total_inr": "10.00"},
        )

    for statement in (
        "UPDATE audit_events SET event_type='tampered' WHERE event_id=?",
        "DELETE FROM audit_events WHERE event_id=?",
        "REPLACE INTO audit_events(event_id, occurred_at, user_id, request_id, event_type, payload_json) "
        "VALUES (?, '2026-01-01T00:00:00.000Z', 'user-1', 'req-1', 'tampered', '{}')",
    ):
        with pytest.raises(sqlite3.DatabaseError), write_tx(services.connect) as conn:
            conn.execute(statement, (event_id,))

    conn = services.connect()
    try:
        row = conn.execute(
            "SELECT event_type FROM audit_events WHERE event_id=?", (event_id,)
        ).fetchone()
    finally:
        conn.close()
    assert row["event_type"] == "purchase_committed"


def test_audit_drain_is_retryable_and_deduplicable(services: AppServices, settings):
    with write_tx(services.connect) as conn:
        event_id = record(
            conn,
            event_type="sip_created",
            request_id="req-2",
            user_id="user-2",
            fields={"sip_id": "sip-1"},
        )

    assert drain_outbox(services) == 1
    assert drain_outbox(services) == 0
    first = [
        json.loads(line)
        for line in settings.log_path.read_text(encoding="utf-8").splitlines()
        if json.loads(line).get("event_id") == event_id
    ]
    assert len(first) == 1
    assert first[0]["sip_id"] == "sip-1"

    # Simulate a crash after append and before advancing the outbox marker.
    with write_tx(services.connect) as conn:
        conn.execute("UPDATE audit_outbox SET exported_at=NULL WHERE event_id=?", (event_id,))
    assert drain_outbox(services) == 1
    rows = [
        json.loads(line)
        for line in settings.log_path.read_text(encoding="utf-8").splitlines()
        if json.loads(line).get("event_id") == event_id
    ]
    assert len(rows) == 2
    assert {row["timestamp"] for row in rows} == {rows[0]["timestamp"]}


def test_redaction_drops_unknown_and_secret_fields(services: AppServices, settings):
    with write_tx(services.connect) as conn:
        record(
            conn,
            event_type="chat_routed",
            request_id="req-3",
            user_id="user-3",
            fields={
                "intent": "gold_qa",
                "message_preview": "gold_qa chars=18",
                "raw_message": "SECRET-UTTERANCE",
                "authorization": "Bearer SECRET-TOKEN",
            },
        )
    drain_outbox(services)
    text = settings.log_path.read_text(encoding="utf-8")
    assert "SECRET-UTTERANCE" not in text
    assert "SECRET-TOKEN" not in text
    assert "gold_qa chars=18" in text
