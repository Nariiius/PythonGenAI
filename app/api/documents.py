"""Authenticated API for synthetic private text documents."""

from __future__ import annotations

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse

from ..domain.idempotency import build_intent, canonical_json
from ..domain.types import Caller
from ..infra.documents import upload_document
from ..services import AppServices
from .deps import get_idempotency_key, get_request_id, get_services, require_buyer
from .schemas import DocumentUploadRequest

router = APIRouter(prefix="/documents", tags=["documents"])


@router.post("")
def upload(
    body: DocumentUploadRequest,
    caller: Caller = Depends(require_buyer),
    services: AppServices = Depends(get_services),
    idempotency_key: str | None = Depends(get_idempotency_key),
    request_id: str = Depends(get_request_id),
) -> JSONResponse:
    payload = {"title": body.title, "text": body.text, "synthetic": body.synthetic}
    fallback = f"document.upload:{canonical_json(payload)}"
    intent = build_intent(
        caller,
        "document.upload",
        idempotency_key,
        payload,
        fallback,
        secret=services.secret,
    )
    result, replayed = upload_document(
        services,
        caller,
        body.title,
        body.text,
        body.synthetic,
        intent,
        request_id=request_id,
    )
    result["idempotent_replay"] = replayed
    return JSONResponse(status_code=200 if replayed else 201, content=result)
