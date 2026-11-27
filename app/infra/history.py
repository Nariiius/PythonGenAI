"""Owned conversation creation and paginated history reads."""

from __future__ import annotations

import json
import uuid
from dataclasses import replace
from datetime import timedelta

from ..domain.clock import utc_now_iso
from ..domain.idempotency import ReplayIntent, apply_replay, find_replay, save_result
from ..domain.types import Caller, DomainError
from .db import write_tx

# The outer query aliases its turn as t and supplies the current UTC timestamp.
LIVE_TURN_DOCUMENTS = """NOT EXISTS (
    SELECT 1 FROM turn_documents td JOIN documents d USING (document_id)
    WHERE td.turn_id=t.turn_id
      AND (d.owner_user_id<>t.owner_user_id OR d.status<>'active' OR d.expires_at<=?)
)"""


def create_conversation(
    services, caller: Caller, intent: ReplayIntent, *, request_id: str
) -> tuple[dict, bool]:
    with write_tx(services.connect) as conn:
        now = services.clock.now()
        replay = find_replay(conn, intent, now)
        if replay:
            original_id = replay.payload["conversation_id"]
            if not conn.execute(
                "SELECT 1 FROM conversations WHERE conversation_id=? AND owner_user_id=? AND expires_at>?",
                (original_id, caller.user_id, utc_now_iso(now)),
            ).fetchone():
                raise DomainError("replay_erased", "The original chat has expired.", status=410)
            return apply_replay(replay.payload), True

        conversation_id = str(uuid.uuid4())
        expiry = now + timedelta(hours=services.settings.conversation_ttl_hours)
        payload = {
            "conversation_id": conversation_id,
            "created_at": utc_now_iso(now),
            "updated_at": utc_now_iso(now),
            "expires_at": utc_now_iso(expiry),
        }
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
        scoped = replace(intent, scope_kind="conversation", scope_id=conversation_id)
        save_result(
            conn,
            scoped,
            payload,
            now,
            http_status=201,
            expires_at=None if intent.explicit else min(expiry, now + timedelta(seconds=60)),
        )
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
            f"""SELECT t.turn_id,t.conversation_id,t.message_safe,t.created_at,t.response_json
                FROM turns t WHERE t.conversation_id=? AND t.owner_user_id=? AND {LIVE_TURN_DOCUMENTS}
                ORDER BY t.created_at,t.turn_id LIMIT ? OFFSET ?""",
            (conversation_id, caller.user_id, now, limit + 1, offset),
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


def export_history(services, caller: Caller) -> dict:
    now = utc_now_iso(services.clock.now())
    conn = services.connect()
    try:
        conn.execute("BEGIN")
        conversations = conn.execute(
            """SELECT conversation_id,created_at,updated_at,expires_at
               FROM conversations WHERE owner_user_id=? AND expires_at>?
               ORDER BY created_at,conversation_id LIMIT 10001""",
            (caller.user_id, now),
        ).fetchall()
        turns = conn.execute(
            f"""SELECT t.turn_id,t.conversation_id,t.message_safe,t.created_at,t.response_json
                FROM turns t JOIN conversations c USING(conversation_id)
                WHERE t.owner_user_id=? AND c.owner_user_id=? AND c.expires_at>?
                  AND {LIVE_TURN_DOCUMENTS}
                ORDER BY t.created_at,t.turn_id LIMIT 10001""",
            (caller.user_id, caller.user_id, now, now),
        ).fetchall()
        preferences = conn.execute(
            """SELECT key,value,updated_at,expires_at FROM preferences
               WHERE owner_user_id=? AND expires_at>? ORDER BY key""",
            (caller.user_id, now),
        ).fetchall()
    finally:
        conn.close()
    if len(conversations) > 10000 or len(turns) > 10000:
        raise DomainError("history_too_large", "History export exceeds the demo limit.", status=413)
    turns_by_conversation: dict[str, list[dict]] = {}
    for row in turns:
        turn = json.loads(row["response_json"])
        turn["message"] = row["message_safe"]
        turns_by_conversation.setdefault(row["conversation_id"], []).append(turn)
    return {
        "schema_version": 1,
        "conversations": [
            {
                "conversation": dict(row),
                "turns": turns_by_conversation.get(row["conversation_id"], []),
            }
            for row in conversations
        ],
        "preferences": [dict(row) for row in preferences],
    }


def delete_chat_and_memory(
    services, caller: Caller, intent: ReplayIntent, *, request_id: str
) -> tuple[dict, bool]:
    now = services.clock.now()
    stamp = utc_now_iso(now)
    payload = {"deleted": True}
    with write_tx(services.connect) as conn:
        replay = find_replay(conn, intent, now)
        if replay:
            return apply_replay(replay.payload), True
        conversations = conn.execute(
            "SELECT conversation_id FROM conversations WHERE owner_user_id=?",
            (caller.user_id,),
        ).fetchall()
        preferences = conn.execute(
            "SELECT key FROM preferences WHERE owner_user_id=?", (caller.user_id,)
        ).fetchall()
        for row in conversations:
            conversation_id = row["conversation_id"]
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
        conn.execute("DELETE FROM preferences WHERE owner_user_id=?", (caller.user_id,))
        for row in preferences:
            from ..domain.idempotency import erase_scope

            erase_scope(
                conn,
                scope_kind="preference",
                scope_id=f"{caller.user_id}:{row['key']}",
            )
        conn.execute(
            """UPDATE idempotency_records SET erased=1,response_json=NULL
               WHERE owner_user_id=? AND scope_kind='conversation' AND scope_id IS NULL
               AND erased=0""",
            (caller.user_id,),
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
            event_type="privacy_deleted",
            request_id=request_id,
            user_id=caller.user_id,
            occurred_at=now,
            fields={"status": "chat_and_memory_deleted"},
        )
    return payload, False
