from datetime import UTC, datetime, timedelta

from app.domain.clock import FixedClock, utc_now_iso
from app.domain.types import Caller
from app.infra.db import write_tx
from app.infra.maintenance import sweep_expired


def _caller(services):
    conn = services.connect()
    try:
        row = conn.execute("SELECT * FROM users WHERE role='buyer' LIMIT 1").fetchone()
    finally:
        conn.close()
    return Caller(row["user_id"], row["tenant_id"], row["role"])


def test_gc_expires_bounded_private_state_without_touching_ledger_or_audit(
    client, buyer_a, services
):
    now = datetime(2027, 1, 1, tzinfo=UTC)
    services.clock = FixedClock(now)
    caller = _caller(services)

    client.post(
        "/memory",
        headers=buyer_a,
        json={"key": "reply_language", "value": "hinglish", "consent": True},
    )
    chat = client.post(
        "/chat",
        headers={**buyer_a, "Idempotency-Key": "gc-expired-chat"},
        json={"message": "Is gold a good investment?"},
    ).json()
    expired = utc_now_iso(now - timedelta(seconds=1))
    with write_tx(services.connect) as conn:
        conn.execute(
            "UPDATE conversations SET expires_at=? WHERE conversation_id=?",
            (expired, chat["conversation_id"]),
        )
        conn.execute(
            "UPDATE preferences SET expires_at=? WHERE owner_user_id=? AND key='reply_language'",
            (expired, caller.user_id),
        )
        conn.execute(
            "UPDATE idempotency_records SET expires_at=? WHERE owner_user_id=? AND operation='chat.turn'",
            (expired, caller.user_id),
        )
        conn.execute(
            "INSERT INTO budgets(bucket_name,scope_key,window_start,used,expires_at) VALUES ('chat','buyer',1,1,?)",
            (expired,),
        )
        audit_before = conn.execute("SELECT COUNT(*) FROM audit_events").fetchone()[0]

    result = sweep_expired(services, limit=1)
    assert result["conversations_expired"] == 1
    assert result["preferences_expired"] == 1
    assert result["replays_expired"] == 1
    assert result["budgets_expired"] == 1
    assert result["has_more"] is False
    conn = services.connect()
    try:
        turns = conn.execute(
            "SELECT COUNT(*) FROM turns WHERE turn_id=?", (chat["turn_id"],)
        ).fetchone()[0]
        ledger = conn.execute("SELECT COUNT(*) FROM ledger").fetchone()[0]
        audit = conn.execute("SELECT COUNT(*) FROM audit_events").fetchone()[0]
        remaining = conn.execute(
            "SELECT COUNT(*) FROM preferences WHERE owner_user_id=?", (caller.user_id,)
        ).fetchone()[0]
    finally:
        conn.close()
    assert turns == 0 and remaining == 0
    assert ledger == 0 and audit == audit_before


def test_gc_limit_validation_is_bounded(services):
    try:
        sweep_expired(services, limit=0)
    except Exception as exc:
        assert getattr(exc, "code", None) == "invalid_gc_limit"
    else:
        raise AssertionError("out-of-range limit was accepted")
