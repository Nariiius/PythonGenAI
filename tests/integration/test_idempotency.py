from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import pytest

from app.domain.idempotency import (
    apply_replay,
    build_intent,
    canonical_json,
    find_replay,
    save_result,
)
from app.domain.types import Caller, DomainError
from app.infra.db import write_tx


def _caller(services):
    conn = services.connect()
    try:
        row = conn.execute("SELECT * FROM users WHERE role='buyer' LIMIT 1").fetchone()
    finally:
        conn.close()
    return Caller(user_id=row["user_id"], tenant_id=row["tenant_id"], role=row["role"])


def test_canonical_json_is_stable_and_exact():
    left = {"b": Decimal("10.00"), "a": date(2027, 1, 2), "c": datetime(2027, 1, 2, tzinfo=UTC)}
    right = {"a": date(2027, 1, 2), "c": datetime(2027, 1, 2, tzinfo=UTC), "b": Decimal("10.00")}
    assert canonical_json(left) == canonical_json(right)
    assert "10.00" in canonical_json(left)


def test_explicit_key_is_scoped_to_owner_and_payload(services):
    caller = _caller(services)
    first = build_intent(
        caller, "purchase.confirm", "key-1", {"proposal_id": "p-1"}, "fb", secret=services.secret
    )
    same = build_intent(
        caller, "purchase.confirm", "key-1", {"proposal_id": "p-1"}, "fb", secret=services.secret
    )
    changed = build_intent(
        caller, "purchase.confirm", "key-1", {"proposal_id": "p-2"}, "fb", secret=services.secret
    )
    assert first.key_digest == same.key_digest
    assert first.request_digest == same.request_digest
    assert first.request_digest != changed.request_digest


def test_save_and_find_replay(services):
    caller = _caller(services)
    now = datetime(2027, 1, 1, tzinfo=UTC)
    intent = build_intent(
        caller, "purchase.preview", "key-1", {"total_inr": "10.00"}, "fb", secret=services.secret
    )
    with write_tx(services.connect) as conn:
        save_result(conn, intent, {"proposal_id": "p-1"}, now, http_status=201)
    conn = services.connect()
    try:
        stored = find_replay(conn, intent, now + timedelta(seconds=1))
    finally:
        conn.close()
    assert stored is not None
    assert stored.http_status == 201
    assert stored.payload == {"proposal_id": "p-1"}
    assert apply_replay(stored.payload)["idempotent_replay"] is True


def test_reused_key_with_changed_payload_is_rejected(services):
    caller = _caller(services)
    now = datetime(2027, 1, 1, tzinfo=UTC)
    first = build_intent(
        caller, "purchase.confirm", "key-1", {"proposal_id": "p-1"}, "fb", secret=services.secret
    )
    changed = build_intent(
        caller, "purchase.confirm", "key-1", {"proposal_id": "p-2"}, "fb", secret=services.secret
    )
    with write_tx(services.connect) as conn:
        save_result(conn, first, {"ok": True}, now)
    conn = services.connect()
    try:
        with pytest.raises(DomainError) as exc:
            find_replay(conn, changed, now)
    finally:
        conn.close()
    assert exc.value.code == "idempotency_mismatch"
    assert exc.value.status == 409


def test_expired_fallback_can_be_replaced(services):
    caller = _caller(services)
    now = datetime(2027, 1, 1, tzinfo=UTC)
    intent = build_intent(
        caller, "chat", None, {"message": "hi"}, "chat:hi", secret=services.secret
    )
    with write_tx(services.connect) as conn:
        save_result(
            conn,
            intent,
            {"turn_id": "t-1"},
            now,
            expires_at=now + timedelta(seconds=60),
        )
    conn = services.connect()
    try:
        assert find_replay(conn, intent, now + timedelta(seconds=61)) is None
    finally:
        conn.close()


def test_erased_replay_is_gone(services):
    caller = _caller(services)
    now = datetime(2027, 1, 1, tzinfo=UTC)
    intent = build_intent(caller, "chat", "key-1", {"message": "hi"}, "fb", secret=services.secret)
    with write_tx(services.connect) as conn:
        save_result(conn, intent, {"turn_id": "t-1"}, now)
        conn.execute(
            "UPDATE idempotency_records SET erased=1, response_json=NULL WHERE owner_user_id=?",
            (caller.user_id,),
        )
    conn = services.connect()
    try:
        with pytest.raises(DomainError) as exc:
            find_replay(conn, intent, now)
    finally:
        conn.close()
    assert exc.value.code == "replay_erased"
    assert exc.value.status == 410


@pytest.mark.parametrize("kind", ["purchases", "sips"])
def test_preview_fingerprints_canonical_inr(client, buyer_a, kind):
    path = f"/{kind}/preview"
    headers = {**buyer_a, "Idempotency-Key": "canonical-inr"}
    fields = {"frequency": "daily"} if kind == "sips" else {}
    first = client.post(path, headers=headers, json={"total_inr": "500", **fields})
    assert first.status_code == 201
    for equivalent in ("500.0", "500.00", " 0500 "):
        replay = client.post(path, headers=headers, json={"total_inr": equivalent, **fields})
        assert replay.status_code == 200
        assert replay.json()["proposal_id"] == first.json()["proposal_id"]
    conflict = client.post(path, headers=headers, json={"total_inr": "500.01", **fields})
    assert conflict.status_code == 409
