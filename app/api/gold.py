"""Purchase previews, explicit confirmation and caller-owned ledger reads."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from fastapi.responses import JSONResponse

from ..domain.idempotency import build_intent, canonical_json
from ..domain.money import parse_amount
from ..domain.purchases import confirm_purchase, list_ledger, preview_purchase
from ..domain.serializers import receipt_dict
from ..domain.types import Caller
from ..services import AppServices
from .deps import (
    get_idempotency_key,
    get_request_id,
    get_services,
    require_buyer,
)
from .schemas import PurchaseConfirmRequest, PurchasePreviewRequest

router = APIRouter(tags=["gold"])


@router.post("/purchases/preview")
def purchase_preview(
    body: PurchasePreviewRequest,
    caller: Caller = Depends(require_buyer),
    services: AppServices = Depends(get_services),
    idempotency_key: str | None = Depends(get_idempotency_key),
    request_id: str = Depends(get_request_id),
) -> JSONResponse:
    amount = parse_amount(
        body.total_inr,
        minimum=services.settings.min_purchase_inr,
        maximum=services.settings.max_purchase_inr,
    )
    request_data = {"total_inr": format(amount, ".2f")}
    intent = build_intent(
        caller,
        "purchase.preview",
        idempotency_key,
        request_data,
        f"purchase.preview:{canonical_json(request_data)}",
        secret=services.secret,
        prior_payload={"total_inr": body.total_inr},
    )
    payload, replay = preview_purchase(services, caller, amount, intent, request_id=request_id)
    payload["idempotent_replay"] = replay
    return JSONResponse(status_code=200 if replay else 201, content=payload)


@router.post("/purchases")
def purchase_confirm(
    body: PurchaseConfirmRequest,
    caller: Caller = Depends(require_buyer),
    services: AppServices = Depends(get_services),
    idempotency_key: str | None = Depends(get_idempotency_key),
    request_id: str = Depends(get_request_id),
) -> JSONResponse:
    fallback = f"purchase.confirm:{body.proposal_id}"
    intent = build_intent(
        caller,
        "purchase.confirm",
        idempotency_key,
        {"proposal_id": body.proposal_id},
        fallback,
        secret=services.secret,
        scope_kind="proposal",
        scope_id=body.proposal_id,
    )
    payload, replay = confirm_purchase(
        services, caller, body.proposal_id, intent, request_id=request_id
    )
    payload["idempotent_replay"] = replay
    return JSONResponse(status_code=200 if replay else 201, content=payload)


@router.get("/users/{user_id}/ledger")
def ledger_page(
    user_id: str,
    caller: Caller = Depends(require_buyer),
    services: AppServices = Depends(get_services),
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0, le=100_000),
) -> dict:
    if user_id != caller.user_id:
        from ..domain.types import DomainError

        raise DomainError("not_found", "User not found.", status=404)
    page = list_ledger(services, caller, limit=limit, offset=offset)
    return {
        "items": [receipt_dict(item) for item in page.items],
        "limit": page.limit,
        "offset": page.offset,
        "has_more": page.has_more,
    }
