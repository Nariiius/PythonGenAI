"""SIP preview, approval, reads and versioned lifecycle routes."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from fastapi.responses import JSONResponse

from ..domain.idempotency import build_intent, canonical_json
from ..domain.money import parse_amount
from ..domain.serializers import receipt_dict, sip_view_dict
from ..domain.sips import (
    confirm_sip,
    get_sip,
    list_instalments,
    list_sips,
    preview_sip,
    transition_sip,
)
from ..domain.types import Caller, SipRequest
from ..services import AppServices
from .deps import get_idempotency_key, get_request_id, get_services, require_buyer
from .schemas import SipConfirmRequest, SipPreviewRequest, SipTransitionRequest

router = APIRouter(prefix="/sips", tags=["sips"])


@router.post("/preview")
def sip_preview(
    body: SipPreviewRequest,
    caller: Caller = Depends(require_buyer),
    services: AppServices = Depends(get_services),
    idempotency_key: str | None = Depends(get_idempotency_key),
    request_id: str = Depends(get_request_id),
) -> JSONResponse:
    original = body.model_dump(mode="json")
    amount = parse_amount(
        body.total_inr,
        minimum=services.settings.min_purchase_inr,
        maximum=services.settings.max_purchase_inr,
    )
    request_data = {**original, "total_inr": format(amount, ".2f")}
    intent = build_intent(
        caller,
        "sip.preview",
        idempotency_key,
        request_data,
        f"sip.preview:{canonical_json(request_data)}",
        secret=services.secret,
        prior_payload=original,
    )
    payload, replay = preview_sip(
        services,
        caller,
        SipRequest(amount, body.frequency, body.start_date, body.anchor_day),
        intent,
        request_id=request_id,
    )
    payload["idempotent_replay"] = replay
    return JSONResponse(status_code=200 if replay else 201, content=payload)


@router.post("")
def sip_confirm(
    body: SipConfirmRequest,
    caller: Caller = Depends(require_buyer),
    services: AppServices = Depends(get_services),
    idempotency_key: str | None = Depends(get_idempotency_key),
    request_id: str = Depends(get_request_id),
) -> JSONResponse:
    intent = build_intent(
        caller,
        "sip.confirm",
        idempotency_key,
        {"proposal_id": body.proposal_id},
        f"sip.confirm:{body.proposal_id}",
        secret=services.secret,
        scope_kind="proposal",
        scope_id=body.proposal_id,
    )
    payload, replay = confirm_sip(services, caller, body.proposal_id, intent, request_id=request_id)
    payload["idempotent_replay"] = replay
    return JSONResponse(status_code=200 if replay else 201, content=payload)


@router.get("")
def sip_list(
    caller: Caller = Depends(require_buyer),
    services: AppServices = Depends(get_services),
    status: str | None = None,
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0, le=100_000),
) -> dict:
    page = list_sips(services, caller, status=status, limit=limit, offset=offset)
    return {
        "items": [sip_view_dict(item) for item in page.items],
        "limit": page.limit,
        "offset": page.offset,
        "has_more": page.has_more,
    }


@router.get("/{sip_id}")
def sip_get(
    sip_id: str,
    caller: Caller = Depends(require_buyer),
    services: AppServices = Depends(get_services),
) -> dict:
    return sip_view_dict(get_sip(services, caller, sip_id))


@router.get("/{sip_id}/instalments")
def sip_instalments(
    sip_id: str,
    caller: Caller = Depends(require_buyer),
    services: AppServices = Depends(get_services),
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0, le=100_000),
) -> dict:
    page = list_instalments(services, caller, sip_id, limit=limit, offset=offset)
    return {
        "items": [receipt_dict(item) for item in page.items],
        "limit": page.limit,
        "offset": page.offset,
        "has_more": page.has_more,
    }


def _transition(
    action: str,
    sip_id: str,
    body: SipTransitionRequest,
    caller: Caller,
    services: AppServices,
    idempotency_key: str | None,
    request_id: str,
) -> JSONResponse:
    request_data = {"sip_id": sip_id, "action": action, "expected_version": body.expected_version}
    intent = build_intent(
        caller,
        f"sip.{action}",
        idempotency_key,
        request_data,
        f"sip.{action}:{sip_id}:{body.expected_version}",
        secret=services.secret,
        scope_kind="sip",
        scope_id=sip_id,
    )
    payload, replay = transition_sip(
        services,
        caller,
        sip_id,
        action,
        body.expected_version,
        intent,
        request_id=request_id,
    )
    payload["idempotent_replay"] = replay
    return JSONResponse(status_code=200, content=payload)


@router.post("/{sip_id}/pause")
def sip_pause(
    sip_id: str,
    body: SipTransitionRequest,
    caller: Caller = Depends(require_buyer),
    services: AppServices = Depends(get_services),
    idempotency_key: str | None = Depends(get_idempotency_key),
    request_id: str = Depends(get_request_id),
) -> JSONResponse:
    return _transition("pause", sip_id, body, caller, services, idempotency_key, request_id)


@router.post("/{sip_id}/resume")
def sip_resume(
    sip_id: str,
    body: SipTransitionRequest,
    caller: Caller = Depends(require_buyer),
    services: AppServices = Depends(get_services),
    idempotency_key: str | None = Depends(get_idempotency_key),
    request_id: str = Depends(get_request_id),
) -> JSONResponse:
    return _transition("resume", sip_id, body, caller, services, idempotency_key, request_id)


@router.post("/{sip_id}/cancel")
def sip_cancel(
    sip_id: str,
    body: SipTransitionRequest,
    caller: Caller = Depends(require_buyer),
    services: AppServices = Depends(get_services),
    idempotency_key: str | None = Depends(get_idempotency_key),
    request_id: str = Depends(get_request_id),
) -> JSONResponse:
    return _transition("cancel", sip_id, body, caller, services, idempotency_key, request_id)
