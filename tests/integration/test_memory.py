from datetime import UTC, datetime

import pytest

from app.domain.clock import FixedClock
from app.domain.idempotency import build_intent
from app.domain.types import Caller, DomainError
from app.infra.memory import delete_memory, list_memory, save_memory


def _caller(services):
    conn = services.connect()
    try:
        row = conn.execute("SELECT * FROM users WHERE role='buyer' LIMIT 1").fetchone()
    finally:
        conn.close()
    return Caller(row["user_id"], row["tenant_id"], row["role"])


def test_memory_requires_consent_and_expires(services):
    services.clock = FixedClock(datetime(2026, 11, 27, tzinfo=UTC))
    caller = _caller(services)
    intent = build_intent(
        caller,
        "memory.save",
        "memory-1",
        {"key": "reply_language", "value": "hinglish"},
        "fb",
        secret=services.secret,
        scope_kind="preference",
        scope_id=f"{caller.user_id}:reply_language",
    )
    with pytest.raises(DomainError) as exc:
        save_memory(services, caller, "reply_language", "hinglish", False, intent, request_id="r1")
    assert exc.value.code == "consent_required"

    saved, replayed = save_memory(
        services, caller, "reply_language", "hinglish", True, intent, request_id="r2"
    )
    retried, replayed_again = save_memory(
        services, caller, "reply_language", "hinglish", True, intent, request_id="r3"
    )
    assert saved["value"] == "hinglish"
    assert replayed is False and replayed_again is True
    assert retried["updated_at"] == saved["updated_at"]
    assert list_memory(services, caller)["items"][0]["value"] == "hinglish"

    services.clock.advance(days=services.settings.retention_days + 1)
    assert list_memory(services, caller)["items"] == []


def test_delete_preference_erases_old_replay_payload(services):
    caller = _caller(services)
    save_intent = build_intent(
        caller,
        "memory.save",
        "save-1",
        {"key": "detail_level", "value": "brief"},
        "fb",
        secret=services.secret,
        scope_kind="preference",
        scope_id=f"{caller.user_id}:detail_level",
    )
    save_memory(services, caller, "detail_level", "brief", True, save_intent, request_id="r1")
    delete_intent = build_intent(
        caller,
        "memory.delete",
        "delete-1",
        {"key": "detail_level"},
        "fb",
        secret=services.secret,
        scope_kind="preference",
        scope_id=f"{caller.user_id}:detail_level",
    )
    result, replayed = delete_memory(
        services, caller, "detail_level", delete_intent, request_id="r2"
    )
    assert result["deleted"] is True and replayed is False
    assert list_memory(services, caller)["items"] == []
    conn = services.connect()
    try:
        row = conn.execute(
            "SELECT erased,response_json FROM idempotency_records WHERE operation='memory.save'"
        ).fetchone()
    finally:
        conn.close()
    assert row["erased"] == 1
    assert row["response_json"] is None
