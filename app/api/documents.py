"""Authenticated API for synthetic private text documents."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from fastapi.responses import JSONResponse, PlainTextResponse

from ..domain.idempotency import build_intent, canonical_json
from ..domain.types import Caller
from ..infra.documents import delete_document, download_document, list_documents, upload_document
from ..services import AppServices
from .deps import get_idempotency_key, get_request_id, get_services, require_buyer
from .schemas import DocumentUploadRequest

router = APIRouter(prefix="/documents", tags=["documents"])


@router.get("")
def list_owned(
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0, le=100_000),
    caller: Caller = Depends(require_buyer),
    services: AppServices = Depends(get_services),
) -> dict:
    return list_documents(services, caller, limit=limit, offset=offset)


@router.get("/{document_id}")
def download_owned(
    document_id: str,
    caller: Caller = Depends(require_buyer),
    services: AppServices = Depends(get_services),
) -> PlainTextResponse:
    document, content = download_document(services, caller, document_id)
    return PlainTextResponse(
        content=content.decode("utf-8"),
        headers={"X-Document-ID": document["document_id"]},
    )


@router.delete("/{document_id}")
def remove_owned(
    document_id: str,
    caller: Caller = Depends(require_buyer),
    services: AppServices = Depends(get_services),
    idempotency_key: str | None = Depends(get_idempotency_key),
    request_id: str = Depends(get_request_id),
) -> JSONResponse:
    payload = {"document_id": document_id}
    intent = build_intent(
        caller,
        "document.delete",
        idempotency_key,
        payload,
        f"document.delete:{document_id}",
        secret=services.secret,
        scope_kind="document",
        scope_id=document_id,
    )
    result, replayed = delete_document(
        services, caller, document_id, intent, request_id=request_id
    )
    result["idempotent_replay"] = replayed
    return JSONResponse(status_code=200, content=result)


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
