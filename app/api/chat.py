"""Authenticated offline chat endpoint."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from fastapi.responses import JSONResponse

from ..agent.guardrails import normalize_text
from ..agent.service import chat_turn
from ..domain.idempotency import build_intent
from ..domain.types import Caller, DomainError
from ..infra.history import (
    create_conversation,
    delete_conversation,
    list_conversations,
    list_turns,
)
from ..services import AppServices
from .deps import get_idempotency_key, get_request_id, get_services, require_buyer
from .schemas import ChatRequest

router = APIRouter(tags=["chat"])


@router.post("/conversations")
def new_conversation(
    caller: Caller = Depends(require_buyer),
    services: AppServices = Depends(get_services),
    idempotency_key: str | None = Depends(get_idempotency_key),
    request_id: str = Depends(get_request_id),
) -> JSONResponse:
    intent = build_intent(
        caller,
        "conversation.create",
        idempotency_key,
        {},
        "conversation.create",
        secret=services.secret,
    )
    payload, replayed = create_conversation(services, caller, intent, request_id=request_id)
    payload["idempotent_replay"] = replayed
    return JSONResponse(status_code=200 if replayed else 201, content=payload)


@router.get("/conversations")
def conversations(
    caller: Caller = Depends(require_buyer),
    services: AppServices = Depends(get_services),
) -> dict:
    return list_conversations(services, caller)


@router.get("/conversations/{conversation_id}/turns")
def conversation_turns(
    conversation_id: str,
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    caller: Caller = Depends(require_buyer),
    services: AppServices = Depends(get_services),
) -> dict:
    return list_turns(services, caller, conversation_id, limit=limit, offset=offset)


@router.delete("/conversations/{conversation_id}")
def remove_conversation(
    conversation_id: str,
    caller: Caller = Depends(require_buyer),
    services: AppServices = Depends(get_services),
    idempotency_key: str | None = Depends(get_idempotency_key),
    request_id: str = Depends(get_request_id),
) -> JSONResponse:
    body = {"conversation_id": conversation_id}
    intent = build_intent(
        caller,
        "conversation.delete",
        idempotency_key,
        body,
        f"conversation.delete:{conversation_id}:{request_id}",
        secret=services.secret,
        scope_kind="privacy_action",
        scope_id=f"conversation:{conversation_id}",
    )
    payload, replayed = delete_conversation(
        services, caller, conversation_id, intent, request_id=request_id
    )
    payload["idempotent_replay"] = replayed
    return JSONResponse(status_code=200, content=payload)


@router.post("/chat")
def chat(
    body: ChatRequest,
    caller: Caller = Depends(require_buyer),
    services: AppServices = Depends(get_services),
    idempotency_key: str | None = Depends(get_idempotency_key),
    request_id: str = Depends(get_request_id),
) -> JSONResponse:
    limit = services.settings.chat_message_limit
    if len(body.message) > limit:
        raise DomainError(
            "chat_message_too_long",
            "The message exceeds the chat length limit.",
            status=422,
            details={"limit": limit},
        )
    normalized = normalize_text(body.message)
    request_payload = {
        "message": normalized,
        "conversation_id": body.conversation_id or "default",
    }
    intent = build_intent(
        caller,
        "chat.turn",
        idempotency_key,
        request_payload,
        f"chat:{request_payload['conversation_id']}:{normalized}",
        secret=services.secret,
        scope_kind="conversation",
        scope_id=body.conversation_id,
    )
    payload, replay = chat_turn(
        services,
        caller,
        body.message,
        body.conversation_id,
        intent,
        request_id=request_id,
    )
    payload["idempotent_replay"] = replay
    return JSONResponse(status_code=200, content=payload)
