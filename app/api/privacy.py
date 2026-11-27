"""Owned history export and deletion endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse

from ..domain.idempotency import build_intent
from ..domain.types import Caller
from ..infra.history import delete_chat_and_memory, export_history
from ..services import AppServices
from .deps import get_idempotency_key, get_request_id, get_services, require_buyer

router = APIRouter(prefix="/privacy", tags=["privacy"])


@router.get("/export")
def history_export(
    caller: Caller = Depends(require_buyer),
    services: AppServices = Depends(get_services),
) -> JSONResponse:
    return JSONResponse(
        content=export_history(services, caller),
        headers={"Content-Disposition": 'attachment; filename="chat-history.json"'},
    )


@router.delete("/chat-and-memory")
def delete_all_chat_and_memory(
    caller: Caller = Depends(require_buyer),
    services: AppServices = Depends(get_services),
    idempotency_key: str | None = Depends(get_idempotency_key),
    request_id: str = Depends(get_request_id),
) -> JSONResponse:
    intent = build_intent(
        caller,
        "privacy.delete_chat_and_memory",
        idempotency_key,
        {"delete": "chat_and_memory"},
        f"privacy.delete_chat_and_memory:{request_id}",
        secret=services.secret,
        scope_kind="privacy_action",
        scope_id=f"chat-and-memory:{caller.user_id}",
    )
    payload, replayed = delete_chat_and_memory(services, caller, intent, request_id=request_id)
    payload["idempotent_replay"] = replayed
    return JSONResponse(status_code=200, content=payload)
