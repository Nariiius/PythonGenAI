"""Application factory and lifespan wiring."""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from fastapi.staticfiles import StaticFiles

from .api.chat import router as chat_router
from .api.dashboard import WEB_DIR
from .api.dashboard import router as dashboard_router
from .api.documents import router as documents_router
from .api.errors import domain_error_handler, unhandled_error_handler, validation_error_handler
from .api.gold import router as gold_router
from .api.memory import router as memory_router
from .api.middleware import RequestContextMiddleware
from .api.operations import router as operations_router
from .api.privacy import router as privacy_router
from .api.sips import router as sips_router
from .api.support import router as support_router
from .api.system import router as system_router
from .config import Settings
from .domain.types import DomainError
from .infra.audit import drain_outbox
from .services import AppServices, build_services


def create_app(
    settings: Settings | None = None,
    *,
    services: AppServices | None = None,
) -> FastAPI:
    container = services or build_services(settings or Settings())
    resolved = container.settings

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        container.logger.emit(
            "app_started",
            request_id="startup",
            user_id=None,
            schema_version=resolved.schema_version,
            release_version=resolved.release_version,
            source_version=resolved.source_version,
            access_mode="open_demo" if resolved.open_demo_access else "token",
        )

        async def export_pending() -> None:
            try:
                await asyncio.to_thread(drain_outbox, container)
            except Exception:
                container.logger.emit(
                    "audit_drain_failed",
                    request_id="audit-worker",
                    user_id=None,
                    status="retry_pending",
                    error_code="audit_export_failed",
                )

        stop = asyncio.Event()

        async def export_loop() -> None:
            while not stop.is_set():
                try:
                    await asyncio.wait_for(stop.wait(), timeout=0.25)
                except TimeoutError:
                    await export_pending()

        await export_pending()
        worker = asyncio.create_task(export_loop())
        try:
            yield
        finally:
            stop.set()
            await worker
            await export_pending()
            close_generator = getattr(container.text_generator, "close", None)
            if close_generator is not None:
                close_generator()
            container.logger.emit("app_stopped", request_id="shutdown", user_id=None)
            container.logger.close()

    app = FastAPI(
        title="Simplify Gold Demo",
        version=resolved.release_version,
        docs_url=None,
        redoc_url=None,
        lifespan=lifespan,
    )
    app.state.settings = resolved
    app.state.services = container
    app.add_middleware(RequestContextMiddleware, services=container)
    app.add_exception_handler(DomainError, domain_error_handler)
    app.add_exception_handler(RequestValidationError, validation_error_handler)
    app.add_exception_handler(Exception, unhandled_error_handler)
    app.include_router(system_router)
    app.include_router(dashboard_router)
    app.mount("/static", StaticFiles(directory=WEB_DIR), name="static")
    app.include_router(gold_router)
    app.include_router(chat_router)
    app.include_router(memory_router)
    app.include_router(privacy_router)
    app.include_router(documents_router)
    app.include_router(support_router)
    app.include_router(operations_router)
    app.include_router(sips_router)
    return app
