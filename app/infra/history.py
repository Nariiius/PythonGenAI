"""Owned conversation creation and paginated history reads."""

from __future__ import annotations

import json
import uuid
from datetime import timedelta

from ..domain.clock import utc_now_iso
from ..domain.idempotency import ReplayIntent, apply_replay, find_replay, save_result
from ..domain.types import Caller, DomainError
from .db import write_tx


def create_conversation(
    services, caller: Caller, intent: ReplayIntent, *, request_id: str
) -> tuple[dict, bool]:
    now = services.clock.now()
    conversation_id = str(uuid.uuid4())
    expiry = now + timedelta(hours=services.settings.conversation_ttl_hours)
    payload = {
        "conversation_id": conversation_id,
        "created_at": utc_now_iso(now),
        "updated_at": utc_now_iso(now),
        "expires_at": utc_now_iso(expiry),
    }
    with write_tx(services.connect) as conn:
        replay = find_replay(conn, intent, now)
        if replay:
            return apply_replay(replay.payload), True
        conn.execute(
            """INSERT INTO conversations(
                conversation_id,owner_user_id,is_default,created_at,updated_at,expires_at
            ) VALUES (?,?,0,?,?,?)""",
            (
                conversation_id,
                caller.user_id,
                payload["created_at"],
                payload["updated_at"],
                payload["expires_at"],
            ),
        )
        save_result(conn, intent, payload, now, http_status=201, expires_at=expiry)
        from .audit import record

        record(
            conn,
            event_type="conversation_created",
            request_id=request_id,
            user_id=caller.user_id,
            occurred_at=now,
            fields={"conversation_id": conversation_id},
        )
    return payload, False


def list_conversations(services, caller: Caller) -> dict:
    now = utc_now_iso(services.clock.now())
    conn = services.connect()
    try:
        rows = conn.execute(
            """SELECT conversation_id,created_at,updated_at,expires_at
               FROM conversations WHERE owner_user_id=? AND expires_at>?
               ORDER BY updated_at DESC,conversation_id DESC""",
            (caller.user_id, now),
        ).fetchall()
    finally:
        conn.close()
    return {"items": [dict(row) for row in rows]}


def list_turns(services, caller: Caller, conversation_id: str, *, limit: int, offset: int) -> dict:
    now = utc_now_iso(services.clock.now())
    conn = services.connect()
    try:
        conversation = conn.execute(
            """SELECT 1 FROM conversations
               WHERE conversation_id=? AND owner_user_id=? AND expires_at>?""",
            (conversation_id, caller.user_id, now),
        ).fetchone()
        if conversation is None:
            raise DomainError("not_found", "Conversation not found.", status=404)
        rows = conn.execute(
            """SELECT turn_id,conversation_id,message_safe,created_at,response_json
               FROM turns WHERE conversation_id=? AND owner_user_id=?
               ORDER BY created_at,turn_id LIMIT ? OFFSET ?""",
            (conversation_id, caller.user_id, limit + 1, offset),
        ).fetchall()
    finally:
        conn.close()
    has_more = len(rows) > limit
    items = []
    for row in rows[:limit]:
        item = json.loads(row["response_json"])
        item["message"] = row["message_safe"]
        items.append(item)
    return {"items": items, "limit": limit, "offset": offset, "has_more": has_more}


def delete_conversation(
    services,
    caller: Caller,
    conversation_id: str,
    intent: ReplayIntent,
    *,
    request_id: str,
) -> tuple[dict, bool]:
    now = services.clock.now()
    stamp = utc_now_iso(now)
    payload = {"deleted": True}
    with write_tx(services.connect) as conn:
        replay = find_replay(conn, intent, now)
        if replay:
            return apply_replay(replay.payload), True
        row = conn.execute(
            "SELECT 1 FROM conversations WHERE conversation_id=? AND owner_user_id=?",
            (conversation_id, caller.user_id),
        ).fetchone()
        if row is None:
            raise DomainError("not_found", "Conversation not found.", status=404)
        conn.execute(
            "DELETE FROM turns WHERE conversation_id=? AND owner_user_id=?",
            (conversation_id, caller.user_id),
        )
        conn.execute(
            """UPDATE conversations SET is_default=0,updated_at=?,expires_at=?
               WHERE conversation_id=? AND owner_user_id=?""",
            (stamp, stamp, conversation_id, caller.user_id),
        )
        from ..domain.idempotency import erase_scope

        erase_scope(conn, scope_kind="conversation", scope_id=conversation_id)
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
            fields={"status": "conversation_deleted"},
        )
    return payload, False
