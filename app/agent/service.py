"""Chat orchestration with deterministic routing and explicit financial approval."""

from __future__ import annotations

import json
import re
import time
import uuid
from dataclasses import replace
from datetime import date, datetime, timedelta
from decimal import Decimal

from ..domain.clock import parse_utc, today_ist, utc_now_iso
from ..domain.idempotency import (
    ReplayIntent,
    StoredResponse,
    apply_replay,
    find_replay,
    namespace_fallback,
    save_result,
)
from ..domain.purchases import prepare_purchase, store_purchase_proposal
from ..domain.serializers import turn_dict
from ..domain.sips import store_sip_proposal
from ..domain.types import (
    Caller,
    DomainError,
    DraftTurn,
    Frequency,
    Intent,
    Language,
    SipRequest,
    Turn,
)
from ..infra.budgets import take_budget
from ..infra.db import read_tx, write_tx
from ..infra.history import LIVE_TURN_DOCUMENTS
from ..services import AppServices
from .answer_guard import validate_answer, validate_rephrase, with_disclosure
from .context import (
    amend_decision,
    follow_up_decision,
    latest_offer_id,
    monthly_preview_offer,
    next_choice,
    read_chat_language,
    read_last_choice,
    read_last_proposal,
    read_last_reply,
    read_preferences,
    requested_chat_language,
    resolve_choice,
    resolve_language,
    revoke_proposal,
)
from .facts import fact_texts
from .guardrails import normalize_text
from .interpret import interpret_message
from .replies import draft_reply
from .retrieval import retrieve
from .router import route_message
from .slots import sip_date_slots


def _safe_message(intent: str, text: str) -> str:
    return f"{intent} chars={len(text)}"


_KEEP_VERBATIM = {"confirmation_requires_button", "multiple_requests"}
_PROPOSAL_REVISIONS = {"revised_amount", "revised_sip", "revised_schedule"}
_CASUAL_ASSENT = frozenset(
    {
        "yes",
        "yeah",
        "yep",
        "yes please",
        "ok",
        "okay",
        "sure",
        "proceed",
        "do it",
        "go ahead",
        "haan",
        "han",
        "ha",
        "theek hai",
    }
)


def _model_task(decision, draft: DraftTurn) -> str | None:
    """Which model job, if any, may word this reply. Actions and private data never qualify."""
    if (
        decision.note
        in {
            "quote_tax",
            "ledger_help",
            "fd_comparison",
            "gold_comparison",
            "sip_schedule_explanation",
            "nevermind",
        }
        or decision.document_query
        or draft.actions
        or draft.reason_code in _KEEP_VERBATIM
    ):
        return None
    if draft.intent == Intent.GOLD_QA and draft.outcome == "answered":
        return "answer"
    if draft.intent == Intent.OFF_TOPIC and draft.outcome == "declined":
        return "answer"  # the model declines in its own words; the labels stay off_topic
    if draft.intent == Intent.CLARIFY and draft.outcome == "clarification":
        return "rephrase"
    return None


def _model_fallback(services, caller, request_id, status, error_code, started, version=None):
    services.logger.emit(
        "model_fallback",
        request_id=request_id,
        user_id=caller.user_id,
        model_mode="offline_fallback",
        model_version=version or services.settings.gemini_model,
        prompt_version=services.settings.gemini_prompt_version,
        latency_ms=round((time.perf_counter() - started) * 1000),
        status=status,
        error_code=error_code,
    )


def _generate_conversational_reply(
    services: AppServices,
    caller: Caller,
    message: str,
    decision,
    draft: DraftTurn,
    *,
    now,
    request_id: str,
    previous: tuple[str, str] | None = None,
) -> tuple[DraftTurn, str]:
    task = _model_task(decision, draft)
    if task is None:
        return draft, "offline"
    generator = services.text_generator
    if generator is None:
        return draft, "offline_fallback"
    started = time.perf_counter()
    try:
        budget = take_budget(
            services,
            caller,
            bucket="gemini_chat",
            now=now,
            caller_limit=services.settings.gemini_rate_per_minute,
            global_limit=services.settings.gemini_global_per_minute,
            window_seconds=60,
        )
    except DomainError:
        _model_fallback(
            services, caller, request_id, "budget_unavailable", "model_budget_unavailable", started
        )
        return draft, "offline_fallback"
    if not budget.allowed:
        _model_fallback(
            services, caller, request_id, "budget_exhausted", "model_budget_exhausted", started
        )
        return draft, "offline_fallback"

    language = draft.language.value
    try:
        if task == "answer":
            facts = fact_texts()
            generated = generator.answer(
                message=message,
                language=language,
                facts=facts,
                previous_reply=previous[0] if previous else None,
            )
            text = validate_answer(generated.text, user_message=message, facts="\n".join(facts))
            if text is not None:
                text = with_disclosure(text, language)
        else:
            generated = generator.rephrase(
                message=message, approved_reply=draft.reply, language=language
            )
            text = validate_rephrase(generated.text, approved=draft.reply)
    except Exception:
        _model_fallback(
            services, caller, request_id, "provider_error", "model_unavailable", started
        )
        return draft, "offline_fallback"
    if text is None:
        _model_fallback(
            services,
            caller,
            request_id,
            "output_rejected",
            "model_output_rejected",
            started,
            generated.model_version,
        )
        return draft, "offline_fallback"
    services.logger.emit(
        "model_attempted",
        request_id=request_id,
        user_id=caller.user_id,
        model_mode="model_assisted",
        model_version=generated.model_version,
        prompt_version=services.settings.gemini_prompt_version,
        latency_ms=round((time.perf_counter() - started) * 1000),
        token_usage={"input": generated.input_tokens, "output": generated.output_tokens},
        status="completed",
    )
    return replace(draft, reply=text), "model_assisted"


def _answer_document_query(
    services: AppServices,
    caller: Caller,
    draft: DraftTurn,
    query: str,
    *,
    request_id: str,
) -> tuple[DraftTurn, tuple[str, ...]]:
    try:
        wrapper = re.match(
            r"\s*(?:what (?:do|does) |tell me what )?.+?\b(?:say|says)\s+about\s+(.+)",
            query,
            flags=re.IGNORECASE,
        )
        topic = wrapper[1] if wrapper else query
        hits = retrieve(services, caller, topic, limit=2, private_only=True)
    except Exception:
        services.logger.emit(
            "document_search_failed",
            request_id=request_id,
            user_id=caller.user_id,
            status="unavailable",
            error_code="document_search_unavailable",
        )
        reply = (
            "Document search is temporarily unavailable. Please try again shortly."
            if draft.language.value == "en"
            else "Document search abhi unavailable hai. Thodi der baad try karein."
        )
        return (
            replace(
                draft,
                reply=reply,
                outcome="unavailable",
                reason_code="document_search_unavailable",
            ),
            (),
        )

    if not hits:
        reply = (
            "I couldn't find a matching passage in your active uploaded documents."
            if draft.language.value == "en"
            else "Aapke active uploaded documents mein matching passage nahi mila."
        )
        return replace(draft, reply=reply, outcome="answered", citations=()), ()

    excerpts = []
    citations = []
    document_ids = []
    for hit in hits[:2]:
        body = hit.body.strip()
        excerpt = body[:500].rstrip() + ("…" if len(body) > 500 else "")
        excerpts.append(f"• {hit.title}: “{excerpt}”")
        citations.append(replace(hit.citation(), excerpt=excerpt))
        if hit.document_id and hit.document_id not in document_ids:
            document_ids.append(hit.document_id)
    intro = (
        "Matching text from your uploaded documents (not independently verified):"
        if draft.language.value == "en"
        else "Aapke uploaded documents se matching text (independently verify nahi kiya hai):"
    )
    return (
        replace(
            draft,
            reply=f"{intro}\n" + "\n".join(excerpts),
            outcome="answered",
            citations=tuple(citations),
        ),
        tuple(document_ids),
    )


def _attach_public_citations(
    services: AppServices,
    caller: Caller,
    decision,
    draft: DraftTurn,
    query: str,
    *,
    request_id: str,
) -> DraftTurn:
    if decision.comparison or draft.intent != Intent.GOLD_QA:
        return draft
    try:
        hits = retrieve(services, caller, query, include_private=False)
    except Exception:
        services.logger.emit(
            "public_source_search_failed",
            request_id=request_id,
            user_id=caller.user_id,
            status="fallback",
            error_code="public_source_search_unavailable",
        )
        return draft
    if not hits:
        return draft
    return replace(draft, citations=tuple(hit.citation() for hit in hits[:2]))


def _privacy_version(conn, user_id: str) -> int:
    row = conn.execute(
        "SELECT version FROM privacy_versions WHERE owner_user_id=?", (user_id,)
    ).fetchone()
    return row["version"] if row else 0


def _require_current_context(
    conn,
    user_id: str,
    version: int,
    conversation_id: str | None,
    now: datetime,
    document_ids: tuple[str, ...] = (),
) -> None:
    active = _privacy_version(conn, user_id) == version
    if active and conversation_id:
        active = (
            conn.execute(
                "SELECT 1 FROM conversations WHERE conversation_id=? AND owner_user_id=? AND expires_at>?",
                (conversation_id, user_id, utc_now_iso(now)),
            ).fetchone()
            is not None
        )
    if active and all(
        conn.execute(
            """SELECT 1 FROM documents WHERE document_id=? AND owner_user_id=?
               AND status='active' AND expires_at>?""",
            (document_id, user_id, utc_now_iso(now)),
        ).fetchone()
        for document_id in document_ids
    ):
        return
    raise DomainError(
        "chat_context_erased",
        "Chat context changed while preparing this reply. Send a fresh message to continue.",
        status=410,
    )


def _chat_replay(conn, intent: ReplayIntent, now: datetime) -> StoredResponse | None:
    replay = find_replay(conn, intent, now)
    if (
        replay
        and not conn.execute(
            f"""SELECT 1 FROM conversations c JOIN turns t USING (conversation_id)
            WHERE c.conversation_id=? AND c.owner_user_id=? AND c.expires_at>?
              AND t.turn_id=? AND t.owner_user_id=c.owner_user_id AND {LIVE_TURN_DOCUMENTS}""",
            (
                replay.payload["conversation_id"],
                intent.owner_user_id,
                utc_now_iso(now),
                replay.payload["turn_id"],
                utc_now_iso(now),
            ),
        ).fetchone()
    ):
        raise DomainError("replay_erased", "The original chat has expired.", status=410)
    return replay


def _proposal_error(draft: DraftTurn, exc: DomainError) -> DraftTurn:
    outcome = "unavailable" if exc.status == 503 else "rejected"
    if exc.code == "sip_start_unclear":
        outcome = "clarification"
    return DraftTurn(
        reply=exc.message,
        intent=draft.intent,
        language=draft.language,
        outcome=outcome,
        reason_code=exc.code,
    )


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
    with read_tx(services.connect) as conn:
        privacy_version = _privacy_version(conn, caller.user_id)
        requested_language = requested_chat_language(message)
        thread_language = requested_language or read_chat_language(
            conn, caller.user_id, conversation_id, now
        )
        offer_id = ""
        if not intent.explicit:
            offer_id = latest_offer_id(conn, caller.user_id, conversation_id, now, message)
            intent = namespace_fallback(
                intent,
                f"privacy:{privacy_version}:offer:{offer_id}"
                + (f":lang:{thread_language}" if thread_language else ""),
                secret=services.secret,
            )
        replay = _chat_replay(conn, intent, now)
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
        now = services.clock.now()
        _require_current_context(conn, caller.user_id, privacy_version, None, now)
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
        stored = _chat_replay(conn, intent, now)
        if stored:
            return apply_replay(stored.payload), True
        preferences = read_preferences(conn, caller.user_id, now)
        previous_id, previous = read_last_choice(conn, caller.user_id, active_conversation_id, now)
        last_reply = read_last_reply(conn, caller.user_id, active_conversation_id, now)
        last_proposal = read_last_proposal(conn, caller.user_id, active_conversation_id, now)
        last_actions = conn.execute(
            """SELECT json_array_length(response_json,'$.actions') FROM turns
               WHERE owner_user_id=? AND conversation_id=? AND created_at>=?
                 AND json_extract(response_json,'$.proposal.proposal_id') IS NULL
               ORDER BY created_at DESC,rowid DESC LIMIT 1""",
            (caller.user_id, active_conversation_id, utc_now_iso(now - timedelta(minutes=10))),
        ).fetchone()
        pending_proposal = conn.execute(
            """SELECT 1 FROM proposals p
               JOIN turns t ON json_extract(t.response_json,'$.proposal.proposal_id')=p.proposal_id
                           AND t.owner_user_id=p.owner_user_id
               WHERE p.owner_user_id=? AND t.conversation_id=?
                 AND p.confirmed_at IS NULL AND p.revoked_at IS NULL AND p.expires_at>?
               LIMIT 1""",
            (
                caller.user_id,
                active_conversation_id,
                utc_now_iso(now),
            ),
        ).fetchone()
        pending_confirmable = bool(
            pending_proposal or (last_actions and (last_actions[0] or 0) > 0)
        )
    conversation_intent = replace(
        intent, scope_kind="conversation", scope_id=active_conversation_id
    )

    initial = resolve_language(route_message(message), message, preferences)
    if thread_language:
        initial = replace(initial, language=thread_language)
    initial = amend_decision(initial, message, last_proposal)
    initial = follow_up_decision(initial, message, last_reply, previous)
    decision = resolve_choice(initial, message, previous)
    # A resolved choice may have the same values as the router's decision.
    continued = decision is not initial
    if not continued:
        decision = interpret_message(
            services,
            caller,
            message,
            initial,
            now=now,
            request_id=request_id,
            previous_reply=last_reply[0] if last_reply else None,
        )
    if (
        decision.note == "confirm_in_chat"
        and not pending_confirmable
        and normalize_text(message).strip(" .!?,") in _CASUAL_ASSENT
    ):
        if (
            last_reply is not None
            and "?" in last_reply[0]
            and last_reply[1]
            in {Intent.GOLD_QA.value, Intent.CLARIFY.value, Intent.OFF_TOPIC.value}
            and services.text_generator is not None
        ):
            decision = replace(decision, intent=Intent.GOLD_QA, note="follow_up_assent")
        else:
            decision = replace(decision, note="ack")
    draft = draft_reply(
        services,
        caller,
        decision,
        message,
        request_id=request_id,
        brief=preferences.get("detail_level") == "brief",
    )
    if decision.note == "quote_tax":
        terms = last_proposal["breakdown"]
        total, gold, gst = (terms[key] for key in ("total_inr", "gold_value_inr", "gst_inr"))
        reply = (
            f"₹{total} ke quote mein ₹{gst} GST included hai. Gold ki value ₹{gold} hai."
            if decision.language == Language.HINGLISH
            else f"The ₹{total} quote already includes ₹{gst} GST. That leaves ₹{gold} in gold."
        )
        draft = replace(draft, reply=reply)
    follow_up = next_choice(services.settings, decision)
    target_proposal_id = None
    if continued:
        target_proposal_id = previous.get("amends_proposal_id")
    elif last_proposal and (decision.note == "nevermind" or decision.note in _PROPOSAL_REVISIONS):
        target_proposal_id = last_proposal.get("proposal_id")
    if follow_up and target_proposal_id:
        follow_up["amends_proposal_id"] = target_proposal_id
    private_document_ids: tuple[str, ...] = ()
    if decision.document_query:
        draft, private_document_ids = _answer_document_query(
            services, caller, draft, message, request_id=request_id
        )
    else:
        draft = _attach_public_citations(
            services, caller, decision, draft, message, request_id=request_id
        )
    draft, model_mode = _generate_conversational_reply(
        services,
        caller,
        message,
        decision,
        draft,
        now=now,
        request_id=request_id,
        previous=last_reply,
    )
    purchase_terms = None
    sip_request = None
    try:
        raw_amount = draft.metadata.get("amount")
        if draft.intent == Intent.BUY_INTENT and raw_amount is not None:
            purchase_terms = prepare_purchase(
                services, Decimal(raw_amount), request_id=request_id, user_id=caller.user_id
            )
        elif draft.intent == Intent.SIP_INTENT:
            if continued and previous.get("schedule"):
                saved = previous["schedule"]
                requested = date.fromisoformat(saved["start"]) if saved["start"] else None
                anchor = saved["anchor"]
            elif decision.note in {"revised_amount", "revised_sip"}:
                requested = date.fromisoformat(last_proposal["start_date"])
                anchor = (
                    last_proposal["anchor_day"] if decision.frequency == Frequency.MONTHLY else None
                )
            else:
                requested, anchor = sip_date_slots(message, today_ist(now))
            if follow_up and (requested or anchor is not None):
                follow_up["schedule"] = {
                    "start": requested.isoformat() if requested else None,
                    "anchor": anchor,
                }
            if raw_amount is not None:
                sip_request = SipRequest(Decimal(raw_amount), decision.frequency, requested, anchor)
    except DomainError as exc:
        follow_up = None
        draft = _proposal_error(draft, exc)

    with write_tx(services.connect) as conn:
        now = services.clock.now()
        _require_current_context(
            conn, caller.user_id, privacy_version, active_conversation_id, now, private_document_ids
        )
        replay = _chat_replay(conn, intent, now)
        if replay:
            return apply_replay(replay.payload), True
        if continued:
            latest_id, _ = read_last_choice(conn, caller.user_id, active_conversation_id, now)
            if latest_id != previous_id or (not intent.explicit and previous_id != offer_id):
                raise DomainError(
                    "chat_context_changed",
                    "The conversation changed. Repeat your selection or enter the full request.",
                    status=409,
                )
        proposal = None
        try:
            if purchase_terms:
                proposal = store_purchase_proposal(
                    conn, services, caller, purchase_terms, now=now, request_id=request_id
                )
            elif sip_request:
                proposal = store_sip_proposal(
                    conn, services, caller, sip_request, now=now, request_id=request_id
                )
        except DomainError as exc:
            draft = _proposal_error(draft, exc)
        revoked_proposal_id = target_proposal_id if proposal or decision.note == "nevermind" else None
        if revoked_proposal_id:
            revoke_proposal(conn, caller.user_id, revoked_proposal_id, now)
        if proposal:
            proposal_id = proposal["proposal_id"]
            draft = replace(
                draft,
                actions=tuple(replace(action, proposal_id=proposal_id) for action in draft.actions),
                proposal_id=proposal_id,
                metadata={**draft.metadata, "proposal": proposal},
            )
        if proposal and decision.note == "monthly_preview":
            start = proposal["start_date"]
            amount = proposal["total_inr"]
            reply = (
                f"Har mahine ₹{amount} ka plan aisa dikhega. Pehli instalment {start} ko hogi. "
                "Dates dekh lijiye. Plan tabhi shuru hoga jab aap confirm karenge."
                if draft.language == Language.HINGLISH
                else f"Here’s how ₹{amount} a month would look. Your first instalment would be "
                f"on {start}. You can review the dates below and decide whether to start."
            )
            draft = replace(draft, reply=reply)
        offer = monthly_preview_offer(conn, caller.user_id, active_conversation_id, draft, message)
        if offer:
            amount = offer["amount_inr"]
            invitation = (
                f"Har mahine ₹{amount} alag rakhna ho toh monthly gold SIP ka schedule dikhaun?"
                if draft.language == Language.HINGLISH
                else f"If you set aside ₹{amount} each month, a gold SIP could do that regularly. "
                "Want to see the schedule?"
            )
            draft = replace(draft, reply=f"{draft.reply} {invitation}")
            follow_up = offer
        turn_id = str(uuid.uuid4())
        turn = Turn(
            conversation_id=active_conversation_id,
            turn_id=turn_id,
            reply=draft.reply,
            created_at=now,
            language=draft.language,
            intent=draft.intent,
            model_mode=model_mode,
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
        if revoked_proposal_id:
            payload["revoked_proposal_id"] = revoked_proposal_id
        if decision.comparison:
            payload["comparison_topic"] = draft.metadata["comparison_topic"]
        if decision.note in {"sip_question", "sip_schedule_explanation"}:
            payload["discussion"] = "sip"
        if requested_language:
            payload["requested_language"] = requested_language.value
        if follow_up:
            payload["follow_up"] = follow_up
        expiry = now + timedelta(hours=services.settings.conversation_ttl_hours)
        conn.execute(
            "INSERT INTO turns(turn_id,conversation_id,owner_user_id,message_safe,intent,language,model_mode,created_at,response_json) VALUES (?,?,?,?,?,?,?,?,?)",
            (
                turn_id,
                active_conversation_id,
                caller.user_id,
                _safe_message(draft.intent.value, message),
                draft.intent.value,
                draft.language.value,
                model_mode,
                utc_now_iso(now),
                json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")),
            ),
        )
        conn.executemany(
            "INSERT INTO turn_documents(turn_id,document_id) VALUES (?,?)",
            [(turn_id, document_id) for document_id in private_document_ids],
        )
        conn.execute(
            "UPDATE conversations SET updated_at=?,expires_at=? WHERE conversation_id=? AND owner_user_id=?",
            (utc_now_iso(now), utc_now_iso(expiry), active_conversation_id, caller.user_id),
        )
        from ..infra.audit import record

        if revoked_proposal_id:
            record(
                conn,
                event_type="proposal_revoked",
                request_id=request_id,
                user_id=caller.user_id,
                occurred_at=now,
                fields={
                    "conversation_id": active_conversation_id,
                    "proposal_id": revoked_proposal_id,
                    "status": "revoked",
                    "reason_code": "superseded" if proposal else "dismissed",
                },
            )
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
                "model_mode": model_mode,
                "message_preview": _safe_message(draft.intent.value, message),
                "proposal_id": draft.proposal_id,
                "security_event": decision.security_event,
                "status": draft.outcome,
                "error_code": draft.reason_code,
                "idempotency_key": intent.key_digest,
            },
        )
        fallback_expiry = now + timedelta(seconds=60)
        if proposal:
            fallback_expiry = min(fallback_expiry, parse_utc(proposal["expires_at"]))
        save_result(
            conn,
            conversation_intent,
            payload,
            now,
            http_status=200,
            expires_at=None if intent.explicit else fallback_expiry,
            retryable=draft.outcome == "unavailable",
        )
    return payload, False
