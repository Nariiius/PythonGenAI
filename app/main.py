"""Application factory.

The full service container is added incrementally; the first unit exposes a
liveness probe so the scaffold is runnable and testable on its own.
"""

from __future__ import annotations

from fastapi import FastAPI

from .config import Settings


def create_app(settings: Settings | None = None) -> FastAPI:
    resolved = settings or Settings()
    app = FastAPI(
        title="Simplify Gold Demo",
        version=resolved.release_version,
        docs_url=None,
        redoc_url=None,
    )
    app.state.settings = resolved

    @app.get("/healthz", tags=["system"])
    def liveness() -> dict[str, str]:
        return {"status": "ok"}

    return app
