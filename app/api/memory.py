"""Authenticated preference controls."""

from __future__ import annotations

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse

from ..domain.idempotency import build_intent, canonical_json
from ..domain.types import Caller
from ..infra.memory import delete_memory, list_memory, save_memory
from ..services import AppServices
from .deps import get_idempotency_key, get_request_id, get_services, require_buyer
from .schemas import MemoryRequest

router = APIRouter(prefix="/memory", tags=["privacy"])


@router.get("")
def memory_list(
    caller: Caller = Depends(require_buyer),
    services: AppServices = Depends(get_services),
) -> dict:
    return list_memory(services, caller)


@router.post("")
def memory_save(
    body: MemoryRequest,
    caller: Caller = Depends(require_buyer),
    services: AppServices = Depends(get_services),
    key: str | None = Depends(get_idempotency_key),
    request_id: str = Depends(get_request_id),
) -> JSONResponse:
    request_data = body.model_dump()
    intent = build_intent(
        caller,
        "memory.save",
        key,
        request_data,
        f"memory.save:{canonical_json(request_data)}",
        secret=services.secret,
        scope_kind="preference",
        scope_id=f"{caller.user_id}:{body.key}",
    )
    payload, replayed = save_memory(
        services, caller, body.key, body.value, body.consent, intent, request_id=request_id
    )
    payload["idempotent_replay"] = replayed
    return JSONResponse(status_code=200, content=payload)


@router.delete("/{key}")
def memory_delete(
    key: str,
    caller: Caller = Depends(require_buyer),
    services: AppServices = Depends(get_services),
    idempotency_key: str | None = Depends(get_idempotency_key),
    request_id: str = Depends(get_request_id),
) -> JSONResponse:
    request_data = {"key": key}
    intent = build_intent(
        caller,
        "memory.delete",
        idempotency_key,
        request_data,
        f"memory.delete:{key}",
        secret=services.secret,
        scope_kind="preference",
        scope_id=f"{caller.user_id}:{key}",
    )
    payload, replayed = delete_memory(services, caller, key, intent, request_id=request_id)
    payload["idempotent_replay"] = replayed
    return JSONResponse(status_code=200, content=payload)
