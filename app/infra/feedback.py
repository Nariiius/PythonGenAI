"""Owned response ratings and privacy-safe operator review rows."""

from __future__ import annotations

from datetime import timedelta

from ..domain.clock import utc_now_iso
from ..domain.idempotency import ReplayIntent, apply_replay, find_replay, save_result
from ..domain.types import Caller, DomainError
from .db import write_tx

_RATINGS = {"helpful", "unhelpful"}


def save_feedback(
    services,
    caller: Caller,
    turn_id: str,
    rating: str,
    intent: ReplayIntent,
    *,
    request_id: str,
) -> tuple[dict, bool]:
    if rating not in _RATINGS:
        raise DomainError("invalid_rating", "Choose helpful or unhelpful.", status=422)
    now = services.clock.now()
    stamp = utc_now_iso(now)
    with write_tx(services.connect) as conn:
        replay = find_replay(conn, intent, now)
        if replay:
            return apply_replay(replay.payload), True
        exists = conn.execute(
            """SELECT 1 FROM turns t JOIN conversations c USING(conversation_id)
               WHERE t.turn_id=? AND t.owner_user_id=? AND c.owner_user_id=? AND c.expires_at>?""",
            (turn_id, caller.user_id, caller.user_id, stamp),
        ).fetchone()
        if exists is None:
            raise DomainError("not_found", "Conversation turn not found.", status=404)
        conn.execute(
            """INSERT INTO feedback(turn_id,owner_user_id,rating,updated_at) VALUES (?,?,?,?)
               ON CONFLICT(turn_id) DO UPDATE SET rating=excluded.rating,
               updated_at=excluded.updated_at WHERE feedback.owner_user_id=excluded.owner_user_id""",
            (turn_id, caller.user_id, rating, stamp),
        )
        payload = {"turn_id": turn_id, "rating": rating, "updated_at": stamp}
        save_result(conn, intent, payload, now, expires_at=now + timedelta(seconds=60))
        from .audit import record

        record(
            conn,
            event_type="feedback_saved",
            request_id=request_id,
            user_id=caller.user_id,
            occurred_at=now,
            fields={"turn_id": turn_id, "rating": rating},
        )
    services.logger.emit(
        "feedback_saved",
        request_id=request_id,
        user_id=caller.user_id,
        turn_id=turn_id,
        rating=rating,
        status="saved",
    )
    return payload, False


def list_feedback(services, *, limit: int, offset: int) -> dict:
    conn = services.connect()
    try:
        rows = conn.execute(
            """SELECT f.turn_id,f.rating,t.intent,t.language,t.model_mode,f.updated_at
               FROM feedback f JOIN turns t ON t.turn_id=f.turn_id
               ORDER BY f.updated_at DESC,f.turn_id DESC LIMIT ? OFFSET ?""",
            (limit + 1, offset),
        ).fetchall()
    finally:
        conn.close()
    has_more = len(rows) > limit
    return {
        "items": [dict(row) for row in rows[:limit]],
        "limit": limit,
        "offset": offset,
        "has_more": has_more,
    }
