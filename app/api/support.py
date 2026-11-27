"""Buyer support and operator ticket review routes."""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, Query
from fastapi.responses import JSONResponse

from ..domain.idempotency import build_intent, canonical_json
from ..domain.types import Caller
from ..infra.feedback import list_feedback, save_feedback
from ..infra.support import get_ticket, list_operator_tickets, list_tickets, open_ticket
from ..infra.support_resolution import resolve_ticket
from ..services import AppServices
from .deps import (
    get_idempotency_key,
    get_request_id,
    get_services,
    require_buyer,
    require_operator,
)
from .schemas import FeedbackRequest, SupportTicketRequest, TicketResolutionRequest

router = APIRouter(tags=["support"])


@router.post("/feedback")
def rate_turn(
    body: FeedbackRequest,
    caller: Caller = Depends(require_buyer),
    services: AppServices = Depends(get_services),
    idempotency_key: str | None = Depends(get_idempotency_key),
    request_id: str = Depends(get_request_id),
) -> JSONResponse:
    payload = {"turn_id": body.turn_id, "rating": body.rating}
    intent = build_intent(
        caller,
        "support.save_feedback",
        idempotency_key,
        payload,
        f"support.save_feedback:{canonical_json(payload)}",
        secret=services.secret,
        scope_kind="turn_feedback",
        scope_id=body.turn_id,
    )
    result, replayed = save_feedback(
        services,
        caller,
        body.turn_id,
        body.rating,
        intent,
        request_id=request_id,
    )
    result["idempotent_replay"] = replayed
    return JSONResponse(status_code=200, content=result)


@router.get("/operator/feedback")
def operator_feedback(
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0, le=100_000),
    _operator: Caller = Depends(require_operator),
    services: AppServices = Depends(get_services),
) -> dict:
    return list_feedback(services, limit=limit, offset=offset)


@router.post("/support/tickets")
def create_ticket(
    body: SupportTicketRequest,
    caller: Caller = Depends(require_buyer),
    services: AppServices = Depends(get_services),
    idempotency_key: str | None = Depends(get_idempotency_key),
    request_id: str = Depends(get_request_id),
) -> JSONResponse:
    payload = {"category": body.category, "turn_id": body.turn_id}
    intent = build_intent(
        caller,
        "support.open_ticket",
        idempotency_key,
        payload,
        f"support.open_ticket:{canonical_json(payload)}",
        secret=services.secret,
    )
    result, replayed = open_ticket(
        services,
        caller,
        body.category,
        body.turn_id,
        intent,
        request_id=request_id,
    )
    result["idempotent_replay"] = replayed
    return JSONResponse(status_code=200 if replayed else 201, content=result)


@router.get("/support/tickets")
def owned_tickets(
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0, le=100_000),
    caller: Caller = Depends(require_buyer),
    services: AppServices = Depends(get_services),
) -> dict:
    return list_tickets(services, caller, limit=limit, offset=offset)


@router.get("/support/tickets/{ticket_id}")
def owned_ticket(
    ticket_id: str,
    caller: Caller = Depends(require_buyer),
    services: AppServices = Depends(get_services),
) -> dict:
    return get_ticket(services, caller, ticket_id)


@router.get("/operator/tickets")
def operator_tickets(
    status: Literal["pending", "resolved"] | None = None,
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0, le=100_000),
    _operator: Caller = Depends(require_operator),
    services: AppServices = Depends(get_services),
) -> dict:
    return list_operator_tickets(services, status=status, limit=limit, offset=offset)


@router.post("/operator/tickets/{ticket_id}/resolve")
def resolve(
    ticket_id: str,
    body: TicketResolutionRequest,
    operator: Caller = Depends(require_operator),
    services: AppServices = Depends(get_services),
    idempotency_key: str | None = Depends(get_idempotency_key),
    request_id: str = Depends(get_request_id),
) -> JSONResponse:
    payload = {"ticket_id": ticket_id, "resolution": body.resolution}
    intent = build_intent(
        operator,
        "support.resolve_ticket",
        idempotency_key,
        payload,
        f"support.resolve_ticket:{canonical_json(payload)}",
        secret=services.secret,
        scope_kind="support_ticket",
        scope_id=ticket_id,
    )
    result, replayed = resolve_ticket(
        services,
        operator,
        ticket_id,
        body.resolution,
        intent,
        request_id=request_id,
    )
    result["idempotent_replay"] = replayed
    return JSONResponse(status_code=200, content=result)
