"""Chat orchestration with deterministic routing and explicit financial approval."""

from __future__ import annotations

import json
import uuid
from dataclasses import replace
from datetime import timedelta
from decimal import Decimal

from ..domain.clock import today_ist, utc_now_iso
from ..domain.idempotency import ReplayIntent, apply_replay, build_intent, find_replay, save_result
from ..domain.purchases import preview_purchase
from ..domain.serializers import turn_dict
from ..domain.sips import preview_sip
from ..domain.types import Action, Caller, DomainError, DraftTurn, SipRequest, Turn
from ..infra.budgets import take_budget
from ..infra.db import write_tx
from ..services import AppServices
from .guardrails import normalize_text
from .replies import draft_reply
from .router import route_message
from .slots import anchor_day_slot


def _safe_message(intent: str, text: str) -> str:
    return f"{intent} chars={len(text)}"


def chat_turn(
    services: AppServices,
    caller: Caller,
    message: str,
    conversation_id: str | None,
    intent: ReplayIntent,
    *,
    request_id: str,
) -> tuple[dict, bool]:
    now = services.clock.now()
    conn = services.connect()
    try:
        replay = find_replay(conn, intent, now)
    finally:
        conn.close()
    if replay:
        services.logger.emit(
            "idempotent_replay",
            request_id=request_id,
            user_id=caller.user_id,
            operation="chat.turn",
            status=replay.http_status,
            idempotency_key=intent.key_digest,
        )
        return apply_replay(replay.payload), True

    budget = take_budget(
        services,
        caller,
        bucket="chat",
        now=now,
        caller_limit=services.settings.chat_rate_per_minute,
        global_limit=services.settings.chat_global_per_minute,
        window_seconds=60,
    )
    if not budget.allowed:
        raise DomainError(
            "rate_limited",
            "Chat request limit reached. Retry after the current minute window.",
            status=429,
            details={"retry_after_seconds": budget.retry_after_seconds},
        )

    with write_tx(services.connect) as conn:
        if conversation_id:
            row = conn.execute(
                """SELECT conversation_id FROM conversations
                   WHERE conversation_id=? AND owner_user_id=? AND expires_at>?""",
                (conversation_id, caller.user_id, utc_now_iso(now)),
            ).fetchone()
            if row is None:
                raise DomainError("not_found", "Conversation not found.", status=404)
            active_conversation_id = conversation_id
        else:
            conn.execute(
                """UPDATE conversations SET is_default=0
                   WHERE owner_user_id=? AND is_default=1 AND expires_at<=?""",
                (caller.user_id, utc_now_iso(now)),
            )
            row = conn.execute(
                """SELECT conversation_id FROM conversations
                   WHERE owner_user_id=? AND is_default=1 AND expires_at>?""",
                (caller.user_id, utc_now_iso(now)),
            ).fetchone()
            if row:
                active_conversation_id = row["conversation_id"]
            else:
                active_conversation_id = str(uuid.uuid4())
                expiry = now + timedelta(hours=services.settings.conversation_ttl_hours)
                conn.execute(
                    "INSERT INTO conversations(conversation_id,owner_user_id,is_default,created_at,updated_at,expires_at) VALUES (?,?,1,?,?,?)",
                    (
                        active_conversation_id,
                        caller.user_id,
                        utc_now_iso(now),
                        utc_now_iso(now),
                        utc_now_iso(expiry),
                    ),
                )
        stored = find_replay(conn, intent, now)
        if stored:
            return apply_replay(stored.payload), True
    conversation_intent = replace(
        intent, scope_kind="conversation", scope_id=active_conversation_id
    )

    decision = route_message(message)
    draft = draft_reply(services, caller, decision, message)
    proposal_payload = None
    try:
        if draft.intent.value == "buy_intent" and draft.metadata.get("amount"):
            amount = Decimal(draft.metadata["amount"])
            internal_intent = build_intent(
                caller,
                "purchase.preview",
                None,
                {"total_inr": format(amount, ".2f")},
                f"chat-proposal:{intent.key_digest}",
                secret=services.secret,
                scope_kind="conversation",
                scope_id=active_conversation_id,
            )
            proposal_payload, _ = preview_purchase(
                services, caller, amount, internal_intent, request_id=request_id
            )
            draft = replace(
                draft,
                actions=(
                    Action(
                        "confirm_purchase",
                        "Review and confirm",
                        proposal_id=proposal_payload["proposal_id"],
                    ),
                ),
                proposal_id=proposal_payload["proposal_id"],
                metadata={**draft.metadata, "proposal": proposal_payload},
            )
        elif draft.intent.value == "sip_intent" and draft.metadata.get("amount"):
            amount = Decimal(draft.metadata["amount"])
            normalized = normalize_text(message)
            today = today_ist(now)
            requested = (
                today - timedelta(days=1)
                if "yesterday" in normalized or "kal" in normalized
                else None
            )
            anchor = anchor_day_slot(message)
            if decision.frequency.value != "monthly":
                anchor = None
            internal_intent = build_intent(
                caller,
                "sip.preview",
                None,
                {
                    "amount": format(amount, ".2f"),
                    "frequency": decision.frequency.value,
                    "start_date": requested.isoformat() if requested else None,
                    "anchor_day": anchor,
                },
                f"chat-sip:{intent.key_digest}",
                secret=services.secret,
                scope_kind="conversation",
                scope_id=active_conversation_id,
            )
            proposal_payload, _ = preview_sip(
                services,
                caller,
                SipRequest(amount, decision.frequency, requested, anchor),
                internal_intent,
                request_id=request_id,
            )
            draft = replace(
                draft,
                actions=(
                    Action(
                        "confirm_sip",
                        "Review SIP schedule",
                        proposal_id=proposal_payload["proposal_id"],
                    ),
                ),
                proposal_id=proposal_payload["proposal_id"],
                metadata={**draft.metadata, "proposal": proposal_payload},
            )
    except DomainError as exc:
        draft = DraftTurn(
            reply=exc.message,
            intent=draft.intent,
            language=draft.language,
            outcome="unavailable" if exc.status == 503 else "rejected",
            reason_code=exc.code,
        )

    turn_id = str(uuid.uuid4())
    turn = Turn(
        conversation_id=active_conversation_id,
        turn_id=turn_id,
        reply=draft.reply,
        created_at=now,
        language=draft.language,
        intent=draft.intent,
        model_mode="offline",
        outcome=draft.outcome,
        citations=draft.citations,
        actions=draft.actions,
        proposal_id=draft.proposal_id,
        quote=draft.quote,
        price=draft.price,
        reason_code=draft.reason_code,
        metadata=draft.metadata,
    )
    payload = {**turn_dict(turn), "idempotent_replay": False}
    expiry = now + timedelta(hours=services.settings.conversation_ttl_hours)
    with write_tx(services.connect) as conn:
        replay = find_replay(conn, intent, now)
        if replay:
            return apply_replay(replay.payload), True
        conn.execute(
            "INSERT INTO turns(turn_id,conversation_id,owner_user_id,message_safe,intent,language,model_mode,created_at,response_json) VALUES (?,?,?,?,?,?,?,?,?)",
            (
                turn_id,
                active_conversation_id,
                caller.user_id,
                _safe_message(draft.intent.value, message),
                draft.intent.value,
                draft.language.value,
                "offline",
                utc_now_iso(now),
                json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")),
            ),
        )
        conn.execute(
            "UPDATE conversations SET updated_at=?,expires_at=? WHERE conversation_id=? AND owner_user_id=?",
            (utc_now_iso(now), utc_now_iso(expiry), active_conversation_id, caller.user_id),
        )
        from ..infra.audit import record

        record(
            conn,
            event_type="chat_routed",
            request_id=request_id,
            user_id=caller.user_id,
            occurred_at=now,
            fields={
                "conversation_id": active_conversation_id,
                "turn_id": turn_id,
                "intent": draft.intent.value,
                "language": draft.language.value,
                "model_mode": "offline",
                "message_safe": _safe_message(draft.intent.value, message),
                "proposal_id": draft.proposal_id,
            },
        )
        save_result(
            conn,
            conversation_intent,
            payload,
            now,
            http_status=200,
            expires_at=now + timedelta(seconds=60),
        )
    services.logger.emit(
        "chat_routed",
        request_id=request_id,
        user_id=caller.user_id,
        conversation_id=active_conversation_id,
        turn_id=turn_id,
        intent=draft.intent.value,
        language=draft.language.value,
        model_mode="offline",
        message_preview=_safe_message(draft.intent.value, message),
        proposal_id=draft.proposal_id,
        security_event=decision.security_event,
    )
    return payload, False
