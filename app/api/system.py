"""Liveness, readiness and caller identity."""

from __future__ import annotations

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse

from ..domain.types import Caller
from ..services import AppServices
from .deps import get_caller, get_services

router = APIRouter(tags=["system"])


@router.get("/healthz")
def liveness() -> dict[str, str]:
    return {"status": "ok"}


@router.get("/readyz")
def readiness(services: AppServices = Depends(get_services)) -> JSONResponse:
    try:
        conn = services.connect()
        try:
            check = conn.execute("PRAGMA quick_check").fetchone()[0]
            row = conn.execute("SELECT MAX(version) AS version FROM schema_versions").fetchone()
            version = int(row["version"] or 0) if row else 0
        finally:
            conn.close()
        healthy = check == "ok" and version >= services.settings.schema_version
    except Exception:
        healthy = False
        version = 0
    storage_healthy = healthy and services.object_readiness.check(services.objects)
    if not storage_healthy:
        message = (
            "Document storage is not ready." if healthy else "The local database is not ready."
        )
        return JSONResponse(
            status_code=503,
            content={
                "status": "not_ready",
                "error": {
                    "code": "not_ready",
                    "message": message,
                    "details": {"schema_version": version},
                },
            },
        )
    return JSONResponse(status_code=200, content={"status": "ready", "schema_version": version})


@router.get("/me")
def me(caller: Caller = Depends(get_caller)) -> dict[str, str]:
    return {"user_id": caller.user_id, "role": caller.role}
