"""Authenticated offline chat endpoint."""

from __future__ import annotations

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse

from ..agent.guardrails import normalize_text
from ..agent.service import chat_turn
from ..domain.idempotency import build_intent
from ..domain.types import Caller
from ..services import AppServices
from .deps import get_idempotency_key, get_request_id, get_services, require_buyer
from .schemas import ChatRequest

router = APIRouter(tags=["chat"])


@router.post("/chat")
def chat(
    body: ChatRequest,
    caller: Caller = Depends(require_buyer),
    services: AppServices = Depends(get_services),
    idempotency_key: str | None = Depends(get_idempotency_key),
    request_id: str = Depends(get_request_id),
) -> JSONResponse:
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
