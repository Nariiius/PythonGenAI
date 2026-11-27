"""Operator-controlled write pause route."""

from __future__ import annotations

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse

from ..domain.idempotency import build_intent, canonical_json
from ..domain.types import Caller
from ..infra.operations import set_write_pause
from ..services import AppServices
from .deps import get_idempotency_key, get_request_id, get_services, require_operator
from .schemas import WritePauseRequest

router = APIRouter(prefix="/operator", tags=["operations"])


@router.post("/write-pause")
def write_pause(
    body: WritePauseRequest,
    operator: Caller = Depends(require_operator),
    services: AppServices = Depends(get_services),
    idempotency_key: str | None = Depends(get_idempotency_key),
    request_id: str = Depends(get_request_id),
) -> JSONResponse:
    payload = {"paused": body.paused}
    intent = build_intent(
        operator,
        "operator.write_pause",
        idempotency_key,
        payload,
        f"operator.write_pause:{canonical_json(payload)}",
        secret=services.secret,
    )
    result, replayed = set_write_pause(
        services, operator, body.paused, intent, request_id=request_id
    )
    result["idempotent_replay"] = replayed
    return JSONResponse(status_code=200, content=result)
