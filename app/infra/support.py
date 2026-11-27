"""Owner-scoped support tickets with safe summaries and operator resolution."""

from __future__ import annotations

import json
import uuid
from datetime import timedelta

from ..domain.clock import utc_now_iso
from ..domain.idempotency import ReplayIntent, apply_replay, find_replay, save_result
from ..domain.types import Caller, DomainError
from .db import write_tx

_CATEGORIES = {"question", "purchase", "sip", "account"}
_INTENTS = {
    "gold_qa",
    "price_quote",
    "buy_intent",
    "sip_intent",
    "sip_pause",
    "support",
    "tax_or_finance_oob",
    "off_topic",
    "abuse",
    "clarify",
}
_OUTCOMES = {
    "answered",
    "proposal_pending",
    "clarification",
    "rejected",
    "refused",
    "declined",
    "unavailable",
    "action_pending",
}


def _ticket(row, *, operator: bool = False) -> dict:
    result = {
        "ticket_id": row["ticket_id"],
        "turn_id": row["turn_id"],
        "category": row["category"],
        "status": row["status"],
        "summary_code": row["summary_code"],
        "resolution": row["resolution"],
        "resolved_at": row["resolved_at"],
        "created_at": row["created_at"],
    }
    if operator:
        result["owner_user_id"] = row["owner_user_id"]
    return result


def open_ticket(
    services,
    caller: Caller,
    category: str,
    turn_id: str | None,
    intent: ReplayIntent,
    *,
    request_id: str,
) -> tuple[dict, bool]:
    if category not in _CATEGORIES:
        raise DomainError(
            "invalid_ticket_category", "Choose a supported support category.", status=422
        )
    now = services.clock.now()
    stamp = utc_now_iso(now)
    ticket_id = str(uuid.uuid4())
    with write_tx(services.connect) as conn:
        replay = find_replay(conn, intent, now)
        if replay:
            return apply_replay(replay.payload), True
        summary = f"{category}_request"
        if turn_id is not None:
            turn = conn.execute(
                """SELECT t.intent,t.response_json FROM turns t
                   JOIN conversations c ON c.conversation_id=t.conversation_id
                   WHERE t.turn_id=? AND t.owner_user_id=? AND c.owner_user_id=? AND c.expires_at>?""",
                (turn_id, caller.user_id, caller.user_id, stamp),
            ).fetchone()
            if turn is None:
                raise DomainError("not_found", "Conversation turn not found.", status=404)
            response = json.loads(turn["response_json"])
            safe_intent = turn["intent"] if turn["intent"] in _INTENTS else "unknown"
            outcome = response.get("outcome")
            safe_outcome = outcome if outcome in _OUTCOMES else "unknown"
            summary = f"{category}_{safe_intent}_{safe_outcome}"
        conn.execute(
            """INSERT INTO support_tickets(
                   ticket_id,owner_user_id,turn_id,category,status,summary_code,resolution,
                   resolved_at,created_at
               ) VALUES (?,?,?,?,'pending',?,NULL,NULL,?)""",
            (ticket_id, caller.user_id, turn_id, category, summary, stamp),
        )
        row = conn.execute(
            "SELECT * FROM support_tickets WHERE ticket_id=?", (ticket_id,)
        ).fetchone()
        payload = _ticket(row)
        save_result(
            conn, intent, payload, now, http_status=201, expires_at=now + timedelta(seconds=60)
        )
        from .audit import record

        record(
            conn,
            event_type="support_opened",
            request_id=request_id,
            user_id=caller.user_id,
            occurred_at=now,
            fields={"ticket_id": ticket_id, "category": category, "status": "pending"},
        )
    services.logger.emit(
        "support_opened",
        request_id=request_id,
        user_id=caller.user_id,
        ticket_id=ticket_id,
        category=category,
        status="pending",
    )
    return payload, False


def list_tickets(services, caller: Caller, *, limit: int, offset: int) -> dict:
    conn = services.connect()
    try:
        rows = conn.execute(
            """SELECT * FROM support_tickets WHERE owner_user_id=?
               ORDER BY created_at DESC,ticket_id DESC LIMIT ? OFFSET ?""",
            (caller.user_id, limit + 1, offset),
        ).fetchall()
    finally:
        conn.close()
    has_more = len(rows) > limit
    return {
        "items": [_ticket(row) for row in rows[:limit]],
        "limit": limit,
        "offset": offset,
        "has_more": has_more,
    }


def get_ticket(services, caller: Caller, ticket_id: str) -> dict:
    conn = services.connect()
    try:
        row = conn.execute(
            "SELECT * FROM support_tickets WHERE ticket_id=? AND owner_user_id=?",
            (ticket_id, caller.user_id),
        ).fetchone()
    finally:
        conn.close()
    if row is None:
        raise DomainError("not_found", "Support ticket not found.", status=404)
    return _ticket(row)


def list_operator_tickets(services, *, status: str | None, limit: int, offset: int) -> dict:
    if status not in {None, "pending", "resolved"}:
        raise DomainError("invalid_ticket_status", "Choose pending or resolved.", status=422)
    conn = services.connect()
    try:
        if status is None:
            rows = conn.execute(
                "SELECT * FROM support_tickets ORDER BY created_at DESC,ticket_id DESC LIMIT ? OFFSET ?",
                (limit + 1, offset),
            ).fetchall()
        else:
            rows = conn.execute(
                """SELECT * FROM support_tickets WHERE status=?
                   ORDER BY created_at DESC,ticket_id DESC LIMIT ? OFFSET ?""",
                (status, limit + 1, offset),
            ).fetchall()
    finally:
        conn.close()
    has_more = len(rows) > limit
    return {
        "items": [_ticket(row, operator=True) for row in rows[:limit]],
        "limit": limit,
        "offset": offset,
        "has_more": has_more,
    }
