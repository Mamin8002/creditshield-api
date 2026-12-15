"""Typed transport errors and safe exception-to-HTTP mapping."""

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from creditshield.api.middleware import current_request_id


class ApiProblem(Exception):
    """Expected application/transport error with a stable public code."""

    def __init__(
        self,
        *,
        status_code: int,
        code: str,
        detail: str,
        retry_after: int | None = None,
        fields: list[str] | None = None,
    ) -> None:
        super().__init__(detail)
        self.status_code = status_code
        self.code = code
        self.detail = detail
        self.retry_after = retry_after
        self.fields = fields


def _error_body(code: str, detail: str, fields: list[str] | None = None) -> dict[str, object]:
    body: dict[str, object] = {
        "code": code,
        "detail": detail,
        "trace_id": current_request_id.get(),
    }
    if fields:
        body["field_errors"] = [
            {"path": field[:256], "code": "INVALID_FIELD"} for field in fields[:20] if field
        ]
    return body


def register_exception_handlers(app: FastAPI) -> None:
    @app.exception_handler(ApiProblem)
    async def handle_api_problem(_request: Request, exc: ApiProblem) -> JSONResponse:
        headers = {"Retry-After": str(exc.retry_after)} if exc.retry_after is not None else None
        return JSONResponse(
            status_code=exc.status_code,
            content=_error_body(exc.code, exc.detail, exc.fields),
            headers=headers,
        )

    @app.exception_handler(RequestValidationError)
    async def handle_validation_error(
        _request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        fields = sorted(
            {
                ".".join(str(part) for part in error.get("loc", ()) if part != "body")
                for error in exc.errors()
            }
        )
        return JSONResponse(
            status_code=422,
            content=_error_body("VALIDATION_ERROR", "Request validation failed.", fields),
        )

    @app.exception_handler(Exception)
    async def handle_unexpected_error(request: Request, _exc: Exception) -> JSONResponse:
        logger = request.app.state.logger
        logger.error(
            "request_failed",
            extra={
                "event": "request_failed",
                "request_id": current_request_id.get(),
                "error_code": "INTERNAL_ERROR",
            },
        )
        return JSONResponse(
            status_code=500,
            content=_error_body("INTERNAL_ERROR", "An internal error occurred."),
        )
