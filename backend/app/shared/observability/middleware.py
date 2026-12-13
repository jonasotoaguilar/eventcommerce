"""Request context and access logging.

One request id per HTTP call, accepted from the caller or minted here, echoed in
the response header and attached to every log record emitted while handling it.
It is a plain ASGI middleware on purpose: no task group, so it cannot interfere
with the bounded shutdown contract.
"""

import logging
import time
from contextvars import ContextVar
from typing import Any, Awaitable, Callable
from uuid import uuid4

from app.shared.observability.metrics import increment

logger = logging.getLogger(__name__)

REQUEST_ID_HEADER = "x-request-id"
_request_id: ContextVar[str | None] = ContextVar("request_id", default=None)


def current_request_id() -> str | None:
    return _request_id.get()


def new_request_id() -> str:
    return uuid4().hex


class RequestContextMiddleware:
    def __init__(self, app: Callable[..., Awaitable[Any]]) -> None:
        self._app = app

    async def __call__(self, scope, receive, send) -> None:  # type: ignore[no-untyped-def]
        if scope.get("type") != "http":
            await self._app(scope, receive, send)
            return
        headers = {
            k.decode().lower(): v.decode() for k, v in scope.get("headers") or []
        }
        request_id = headers.get(REQUEST_ID_HEADER) or new_request_id()
        token = _request_id.set(request_id)
        started = time.perf_counter()
        state = {"status": 500}

        async def _send(message):  # type: ignore[no-untyped-def]
            if message.get("type") == "http.response.start":
                state["status"] = int(message.get("status", 500))
                raw_headers = list(message.get("headers") or [])
                raw_headers.append((REQUEST_ID_HEADER.encode(), request_id.encode()))
                message = {**message, "headers": raw_headers}
            await send(message)

        try:
            await self._app(scope, receive, _send)
        finally:
            elapsed_ms = (time.perf_counter() - started) * 1000
            increment(
                "http_requests_total",
                {
                    "method": str(scope.get("method", "")),
                    "status_class": f"{state['status'] // 100}xx",
                },
            )
            logger.info(
                "http_request method=%s path=%s status=%s duration_ms=%.1f "
                "request_id=%s",
                scope.get("method"),
                scope.get("path"),
                state["status"],
                elapsed_ms,
                request_id,
            )
            _request_id.reset(token)
