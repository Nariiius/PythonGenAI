"""ASGI middleware: request IDs, body ceiling, timing and safe logs."""

from __future__ import annotations

import json
import time
import uuid
from typing import Any

from starlette.datastructures import Headers, MutableHeaders


class BodyTooLarge(Exception):
    pass


def _error_body(code: str, message: str, request_id: str) -> bytes:
    return json.dumps(
        {"error": {"code": code, "message": message, "request_id": request_id, "details": {}}}
    ).encode("utf-8")


class RequestContextMiddleware:
    def __init__(self, app: Any, services: Any):
        self.app = app
        self.services = services

    async def __call__(self, scope: dict, receive: Any, send: Any) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        state = scope.setdefault("state", {})
        request_id = str(uuid.uuid4())
        state["request_id"] = request_id
        headers = Headers(scope=scope)
        limit = self.services.settings.request_body_limit
        declared = headers.get("content-length")
        started = time.perf_counter()
        response_started = False
        status_code = 500
        received = 0

        self.services.logger.emit(
            "request_started",
            request_id=request_id,
            user_id=None,
            operation=scope.get("path"),
        )

        if declared:
            try:
                if int(declared) > limit:
                    body = _error_body(
                        "payload_too_large", "Request body is too large.", request_id
                    )
                    await send(
                        {
                            "type": "http.response.start",
                            "status": 413,
                            "headers": [
                                (b"content-type", b"application/json"),
                                (b"content-length", str(len(body)).encode()),
                                (b"x-request-id", request_id.encode()),
                            ],
                        }
                    )
                    await send({"type": "http.response.body", "body": body})
                    self._finish(request_id, state, 413, started)
                    return
            except ValueError:
                pass

        async def receive_wrapper() -> dict:
            nonlocal received
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > limit:
                    raise BodyTooLarge
            return message

        async def send_wrapper(message: dict) -> None:
            nonlocal response_started, status_code
            if message["type"] == "http.response.start":
                response_started = True
                status_code = int(message["status"])
                mutable = MutableHeaders(scope=message)
                mutable["X-Request-ID"] = request_id
                if not scope.get("path", "").startswith("/static/"):
                    mutable.setdefault("Cache-Control", "no-store")
            await send(message)

        try:
            await self.app(scope, receive_wrapper, send_wrapper)
        except BodyTooLarge:
            if not response_started:
                body = _error_body("payload_too_large", "Request body is too large.", request_id)
                await send(
                    {
                        "type": "http.response.start",
                        "status": 413,
                        "headers": [
                            (b"content-type", b"application/json"),
                            (b"content-length", str(len(body)).encode()),
                            (b"x-request-id", request_id.encode()),
                        ],
                    }
                )
                await send({"type": "http.response.body", "body": body})
                status_code = 413
        finally:
            self._finish(request_id, state, status_code, started)

    def _finish(self, request_id: str, state: dict, status_code: int, started: float) -> None:
        self.services.logger.emit(
            "request_finished",
            request_id=request_id,
            user_id=state.get("user_id"),
            status=status_code,
            latency_ms=int((time.perf_counter() - started) * 1000),
        )
