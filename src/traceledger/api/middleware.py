"""Request correlation, body bounds, and secret-safe access metrics."""

from __future__ import annotations

import time
from uuid import uuid4

import structlog
from fastapi import Request
from prometheus_client import Counter, Histogram
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.responses import JSONResponse, Response

from traceledger.api.errors import error_payload

REQUESTS = Counter(
    "traceledger_http_requests_total",
    "HTTP requests handled",
    labelnames=("method", "route", "status"),
)
LATENCY = Histogram(
    "traceledger_http_request_duration_seconds",
    "HTTP request duration",
    labelnames=("method", "route"),
)
UNMATCHED_ROUTE_LABEL = "<unmatched>"


def _declared_length_exceeds_limit(value: str, limit: int) -> bool:
    normalized = value.lstrip("0") or "0"
    rendered_limit = str(limit)
    return len(normalized) > len(rendered_limit) or (
        len(normalized) == len(rendered_limit) and normalized > rendered_limit
    )


class RequestContextMiddleware(BaseHTTPMiddleware):
    def __init__(self, app, *, max_body_bytes: int) -> None:  # type: ignore[no-untyped-def]
        super().__init__(app)
        self.max_body_bytes = max_body_bytes
        self.logger = structlog.get_logger("traceledger.http")

    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        candidate = request.headers.get("X-Request-ID", "")
        request.state.request_id = candidate[:128] if candidate else str(uuid4())
        started = time.perf_counter()
        status_code = 500
        try:
            content_length = request.headers.get("content-length")
            response: Response
            if content_length is not None and (
                not content_length
                or any(character not in "0123456789" for character in content_length)
            ):
                response = JSONResponse(
                    error_payload(
                        request,
                        code="invalid_content_length",
                        message="content-length must be a non-negative decimal integer",
                    ),
                    status_code=400,
                )
            elif content_length is not None and _declared_length_exceeds_limit(
                content_length, self.max_body_bytes
            ):
                response = JSONResponse(
                    error_payload(
                        request,
                        code="body_too_large",
                        message=f"request body exceeds {self.max_body_bytes} bytes",
                    ),
                    status_code=413,
                )
            else:
                chunks: list[bytes] = []
                received = 0
                async for chunk in request.stream():
                    received += len(chunk)
                    if received > self.max_body_bytes:
                        response = JSONResponse(
                            error_payload(
                                request,
                                code="body_too_large",
                                message=f"request body exceeds {self.max_body_bytes} bytes",
                            ),
                            status_code=413,
                        )
                        break
                    chunks.append(chunk)
                else:
                    request._body = b"".join(chunks)
                    response = await call_next(request)
            status_code = response.status_code
            response.headers["X-Request-ID"] = request.state.request_id
            return response
        finally:
            elapsed = time.perf_counter() - started
            route = request.scope.get("route")
            route_path = getattr(route, "path", UNMATCHED_ROUTE_LABEL)
            REQUESTS.labels(request.method, route_path, str(status_code)).inc()
            LATENCY.labels(request.method, route_path).observe(elapsed)
            self.logger.info(
                "http_request",
                request_id=request.state.request_id,
                method=request.method,
                route=route_path,
                status=status_code,
                duration_ms=round(elapsed * 1000, 2),
            )
