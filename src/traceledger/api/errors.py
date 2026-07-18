"""Stable, request-correlated HTTP error responses."""

from __future__ import annotations

from typing import Any

from fastapi import Request
from fastapi.responses import JSONResponse
from pydantic import ValidationError
from starlette.exceptions import HTTPException as StarletteHTTPException

from traceledger.services.ingestion import IngestionError
from traceledger.services.projects import (
    AuthenticationError,
    ConflictError,
    NotFoundError,
)


def error_payload(request: Request, *, code: str, message: str) -> dict[str, Any]:
    return {
        "error": {
            "code": code,
            "message": message,
            "request_id": getattr(request.state, "request_id", None),
        }
    }


async def not_found_handler(request: Request, exc: NotFoundError) -> JSONResponse:
    return JSONResponse(error_payload(request, code="not_found", message=str(exc)), status_code=404)


async def conflict_handler(request: Request, exc: ConflictError) -> JSONResponse:
    return JSONResponse(error_payload(request, code="conflict", message=str(exc)), status_code=409)


async def authentication_handler(request: Request, exc: AuthenticationError) -> JSONResponse:
    return JSONResponse(
        error_payload(request, code="unauthorized", message=str(exc)), status_code=401
    )


async def ingestion_handler(request: Request, exc: IngestionError) -> JSONResponse:
    return JSONResponse(error_payload(request, code=exc.code, message=str(exc)), status_code=422)


async def value_handler(request: Request, exc: ValueError) -> JSONResponse:
    message = "request validation failed" if isinstance(exc, ValidationError) else str(exc)
    return JSONResponse(
        error_payload(request, code="invalid_request", message=message), status_code=422
    )


async def http_exception_handler(request: Request, exc: StarletteHTTPException) -> JSONResponse:
    """Normalize framework errors without reflecting arbitrary exception detail."""

    error = {
        404: ("not_found", "resource not found"),
        405: ("method_not_allowed", "method not allowed"),
    }.get(exc.status_code, ("http_error", "request failed"))
    return JSONResponse(
        error_payload(request, code=error[0], message=error[1]),
        status_code=exc.status_code,
        headers=exc.headers,
    )


async def unexpected_handler(request: Request, exc: Exception) -> JSONResponse:
    """Return a stable response without exposing exception details."""

    del exc
    request_id = getattr(request.state, "request_id", None)
    headers = {"X-Request-ID": request_id} if isinstance(request_id, str) else None
    return JSONResponse(
        error_payload(request, code="internal_error", message="internal server error"),
        status_code=500,
        headers=headers,
    )
