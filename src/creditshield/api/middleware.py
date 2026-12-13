"""Request correlation and metadata-only access logging."""

import logging
import time
from contextvars import ContextVar, Token
from uuid import uuid4

from fastapi import FastAPI, Request
from starlette.middleware.base import RequestResponseEndpoint
from starlette.responses import Response

from creditshield.adapters.logging import log_event

current_request_id: ContextVar[str] = ContextVar("current_request_id", default="")


def register_request_middleware(app: FastAPI, *, service_name: str, environment: str) -> None:
    @app.middleware("http")
    async def correlate_request(request: Request, call_next: RequestResponseEndpoint) -> Response:
        # Ignore caller correlation values so borrower data cannot enter ordinary logs.
        request_id = uuid4().hex
        token: Token[str] = current_request_id.set(request_id)
        started = time.perf_counter()
        try:
            response = await call_next(request)
            response.headers["X-Request-ID"] = request_id
            route = getattr(request.scope.get("route"), "path", "unmatched")
            log_event(
                logging.getLogger("creditshield.http"),
                "request_completed",
                request_id=request_id,
                service_name=service_name,
                environment=environment,
                method=request.method,
                route=route,
                status_code=response.status_code,
                duration_ms=round((time.perf_counter() - started) * 1000, 3),
            )
            return response
        finally:
            current_request_id.reset(token)
