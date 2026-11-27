"""Owned, consent-bound short preferences with expiry and replay protection."""

from __future__ import annotations

from datetime import timedelta

from ..domain.clock import utc_now_iso
from ..domain.idempotency import ReplayIntent, apply_replay, find_replay, save_result
from ..domain.types import Caller, DomainError
from .db import write_tx

ALLOWED_VALUES = {
    "reply_language": {"en", "hinglish"},
    "detail_level": {"brief", "normal"},
}


def list_memory(services, caller: Caller) -> dict:
    now = services.clock.now()
    conn = services.connect()
    try:
        rows = conn.execute(
            "SELECT key,value,updated_at,expires_at FROM preferences WHERE owner_user_id=? AND expires_at>? ORDER BY key",
            (caller.user_id, utc_now_iso(now)),
        ).fetchall()
    finally:
        conn.close()
    return {"items": [dict(row) for row in rows]}


def save_memory(
    services,
    caller: Caller,
    key: str,
    value: str,
    consent: bool,
    intent: ReplayIntent,
    *,
    request_id: str,
) -> tuple[dict, bool]:
    if consent is not True:
        raise DomainError(
            "consent_required", "Explicit consent is required to save a preference.", status=422
        )
    if key not in ALLOWED_VALUES or value not in ALLOWED_VALUES.get(key, set()):
        raise DomainError(
            "invalid_preference", "This preference value is not supported.", status=422
        )
    now = services.clock.now()
    expires = now + timedelta(days=services.settings.retention_days)
    payload = {
        "key": key,
        "value": value,
        "updated_at": utc_now_iso(now),
        "expires_at": utc_now_iso(expires),
    }
    with write_tx(services.connect) as conn:
        replay = find_replay(conn, intent, now)
        if replay:
            return apply_replay(replay.payload), True
        conn.execute(
            """INSERT INTO preferences(owner_user_id,key,value,updated_at,expires_at) VALUES (?,?,?,?,?)
               ON CONFLICT(owner_user_id,key) DO UPDATE SET value=excluded.value,
               updated_at=excluded.updated_at,expires_at=excluded.expires_at""",
            (caller.user_id, key, value, payload["updated_at"], payload["expires_at"]),
        )
        conn.execute(
            """INSERT INTO privacy_versions(owner_user_id,version) VALUES (?,1)
               ON CONFLICT(owner_user_id) DO UPDATE SET version=version+1""",
            (caller.user_id,),
        )
        save_result(conn, intent, payload, now, expires_at=now + timedelta(seconds=60))
        from .audit import record

        record(
            conn,
            event_type="preference_saved",
            request_id=request_id,
            user_id=caller.user_id,
            occurred_at=now,
            fields={"status": "saved"},
        )
    return payload, False


def delete_memory(
    services,
    caller: Caller,
    key: str,
    intent: ReplayIntent,
    *,
    request_id: str,
) -> tuple[dict, bool]:
    if key not in ALLOWED_VALUES:
        raise DomainError("not_found", "Preference not found.", status=404)
    now = services.clock.now()
    payload = {"deleted": True, "idempotent_replay": False}
    with write_tx(services.connect) as conn:
        replay = find_replay(conn, intent, now)
        if replay:
            return apply_replay(replay.payload), True
        conn.execute(
            "DELETE FROM preferences WHERE owner_user_id=? AND key=?", (caller.user_id, key)
        )
        from ..domain.idempotency import erase_scope

        erase_scope(conn, scope_kind="preference", scope_id=f"{caller.user_id}:{key}")
        conn.execute(
            """INSERT INTO privacy_versions(owner_user_id,version) VALUES (?,1)
               ON CONFLICT(owner_user_id) DO UPDATE SET version=version+1""",
            (caller.user_id,),
        )
        save_result(conn, intent, payload, now, expires_at=now + timedelta(seconds=60))
        from .audit import record

        record(
            conn,
            event_type="privacy_deleted",
            request_id=request_id,
            user_id=caller.user_id,
            occurred_at=now,
            fields={"status": "preference_deleted"},
        )
    return payload, False
