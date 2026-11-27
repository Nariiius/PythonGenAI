"""Safe JSON error envelope shared by every route."""

from __future__ import annotations

from typing import Any

from fastapi import Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from ..domain.types import DomainError


def envelope(
    code: str,
    message: str,
    request_id: str,
    details: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return {
        "error": {
            "code": code,
            "message": message,
            "request_id": request_id,
            "details": details or {},
        }
    }


def _request_id(request: Request) -> str:
    return getattr(request.state, "request_id", "") or ""


async def domain_error_handler(request: Request, exc: DomainError) -> JSONResponse:
    headers = {}
    if exc.status == 401:
        headers["WWW-Authenticate"] = "Bearer"
    delay = exc.details.get("retry_after_seconds")
    if exc.status == 429 and type(delay) is int and delay >= 0:
        headers["Retry-After"] = str(delay)
    return JSONResponse(
        status_code=exc.status,
        content=envelope(exc.code, exc.message, _request_id(request), exc.details),
        headers=headers,
    )


async def validation_error_handler(request: Request, exc: RequestValidationError) -> JSONResponse:
    fields = []
    for item in exc.errors():
        location = item.get("loc", ())
        if location:
            fields.append(str(location[-1]))
    safe = sorted({field for field in fields if field.isidentifier()})[:10]
    return JSONResponse(
        status_code=422,
        content=envelope(
            "validation_error",
            "The request payload is invalid.",
            _request_id(request),
            {"fields": safe},
        ),
    )


async def unhandled_error_handler(request: Request, exc: Exception) -> JSONResponse:
    return JSONResponse(
        status_code=500,
        content=envelope(
            "internal_error",
            "Something went wrong. Please retry with the same idempotency key.",
            _request_id(request),
        ),
    )
