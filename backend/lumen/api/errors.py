"""Every API error is `{"code", "message", "details"}` (AGENTS §3), whatever raised it."""

from __future__ import annotations

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException

from lumen.errors import LumenError


def _body(code: str, message: str, details: dict[str, object] | None = None) -> dict[str, object]:
    return {"code": code, "message": message, "details": details or {}}


def add_error_handlers(app: FastAPI) -> None:
    """Install the handlers that give every error the same shape."""

    @app.exception_handler(LumenError)
    async def lumen_error(_: Request, error: LumenError) -> JSONResponse:
        headers = getattr(error, "headers", None)
        return JSONResponse(
            _body(error.code, str(error), error.details), status_code=error.status, headers=headers
        )

    @app.exception_handler(HTTPException)
    async def http_error(_: Request, error: HTTPException) -> JSONResponse:
        code = {404: "not_found", 405: "method_not_allowed", 413: "request_too_large"}.get(
            error.status_code, "http_error"
        )
        return JSONResponse(
            _body(code, str(error.detail)), status_code=error.status_code, headers=error.headers
        )

    @app.exception_handler(RequestValidationError)
    async def validation_error(_: Request, error: RequestValidationError) -> JSONResponse:
        # Field names and problems only: the values could be passwords.
        fields = [
            {"field": ".".join(str(p) for p in problem["loc"][1:]), "problem": problem["msg"]}
            for problem in error.errors()
        ]
        return JSONResponse(
            _body("invalid_request", "Some fields are missing or wrong.", {"fields": fields}),
            status_code=422,
        )
