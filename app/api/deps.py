"""FastAPI dependencies: services, bearer identity and idempotency keys."""

from __future__ import annotations

import re

from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from ..domain.types import Caller, DomainError
from ..infra.auth import authenticate, open_demo_caller
from ..services import AppServices

_bearer = HTTPBearer(auto_error=False)
_KEY_RE = re.compile(r"[A-Za-z0-9._:-]{1,128}\Z")


def get_services(request: Request) -> AppServices:
    return request.app.state.services


def get_request_id(request: Request) -> str:
    return getattr(request.state, "request_id", "") or ""


def get_caller(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer),
    services: AppServices = Depends(get_services),
) -> Caller:
    demo_user = request.headers.get("X-Demo-User")
    if credentials is None and demo_user is not None and services.settings.open_demo_access:
        caller = open_demo_caller(demo_user)
        request.state.user_id = caller.user_id
        request.state.caller = caller
        return caller
    if credentials is None or not credentials.credentials:
        raise DomainError(
            "authentication_required", "A valid demo bearer token is required.", status=401
        )
    caller = authenticate(credentials.credentials, services.connect)
    request.state.user_id = caller.user_id
    request.state.caller = caller
    return caller


def require_buyer(caller: Caller = Depends(get_caller)) -> Caller:
    if caller.role != "buyer":
        raise DomainError("wrong_role", "This route is for buyers.", status=403)
    return caller


def require_operator(caller: Caller = Depends(get_caller)) -> Caller:
    if caller.role != "operator":
        raise DomainError("wrong_role", "This route is for the demo operator.", status=403)
    return caller


def get_idempotency_key(request: Request) -> str | None:
    value = request.headers.get("Idempotency-Key")
    if value is None:
        return None
    if not _KEY_RE.fullmatch(value):
        raise DomainError(
            "invalid_idempotency_key",
            "Idempotency-Key must be 1-128 letters, digits, dots, underscores, colons or hyphens.",
            status=422,
        )
    return value
