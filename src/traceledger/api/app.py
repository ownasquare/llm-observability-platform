"""FastAPI application composition."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.middleware.cors import CORSMiddleware
from starlette.middleware.trustedhost import TrustedHostMiddleware

from traceledger import __version__
from traceledger.api.errors import (
    authentication_handler,
    conflict_handler,
    error_payload,
    http_exception_handler,
    ingestion_handler,
    not_found_handler,
    unexpected_handler,
    value_handler,
)
from traceledger.api.middleware import RequestContextMiddleware
from traceledger.api.routes import (
    alerts,
    analytics,
    budgets,
    events,
    exports,
    health,
    pricing,
    projects,
)
from traceledger.config import Settings
from traceledger.container import Container
from traceledger.logging import configure_logging
from traceledger.services.ingestion import IngestionError
from traceledger.services.pricing import load_catalog, sync_catalog
from traceledger.services.projects import (
    AuthenticationError,
    ConflictError,
    NotFoundError,
    ensure_demo_workspace,
)


def create_app(
    settings: Settings | None = None,
    *,
    container: Container | None = None,
) -> FastAPI:
    resolved_container = container or Container.build(settings)
    resolved_settings = resolved_container.settings
    configure_logging(resolved_settings)

    @asynccontextmanager
    async def lifespan(application: FastAPI) -> AsyncIterator[None]:
        application.state.container = resolved_container
        if resolved_settings.environment == "test" and resolved_settings.database_url.startswith(
            "sqlite"
        ):
            resolved_container.database.create_schema()
        if resolved_settings.demo_mode:
            with resolved_container.database.session() as session:
                ensure_demo_workspace(session)
                sync_catalog(session, load_catalog(resolved_settings.pricing_catalog_path))
        try:
            yield
        finally:
            resolved_container.close()

    application = FastAPI(
        title="TraceLedger API",
        summary="Production LLM telemetry, FinOps, reliability, and feedback",
        version=__version__,
        docs_url=None if resolved_settings.environment == "production" else "/docs",
        redoc_url=None if resolved_settings.environment == "production" else "/redoc",
        lifespan=lifespan,
    )
    application.state.container = resolved_container
    application.add_middleware(
        CORSMiddleware,
        allow_origins=resolved_settings.cors_origins,
        allow_credentials=False,
        allow_methods=["GET", "POST", "PATCH", "DELETE"],
        allow_headers=["Authorization", "Content-Type", "X-Admin-Token", "X-Request-ID"],
    )
    application.add_middleware(
        TrustedHostMiddleware,
        allowed_hosts=resolved_settings.trusted_hosts,
    )
    application.add_middleware(
        RequestContextMiddleware,
        max_body_bytes=resolved_settings.ingest_max_body_bytes,
    )

    application.add_exception_handler(NotFoundError, not_found_handler)  # type: ignore[arg-type]
    application.add_exception_handler(ConflictError, conflict_handler)  # type: ignore[arg-type]
    application.add_exception_handler(AuthenticationError, authentication_handler)  # type: ignore[arg-type]
    application.add_exception_handler(IngestionError, ingestion_handler)  # type: ignore[arg-type]
    application.add_exception_handler(ValueError, value_handler)  # type: ignore[arg-type]
    application.add_exception_handler(StarletteHTTPException, http_exception_handler)  # type: ignore[arg-type]
    application.add_exception_handler(Exception, unexpected_handler)

    @application.exception_handler(RequestValidationError)
    async def validation_handler(request: Request, exc: RequestValidationError) -> JSONResponse:
        del exc
        return JSONResponse(
            error_payload(request, code="validation_error", message="request validation failed"),
            status_code=422,
        )

    @application.get("/", include_in_schema=False)
    def root() -> dict[str, str]:
        return {"service": "TraceLedger", "version": __version__, "health": "/health/ready"}

    for api_router in (
        health.router,
        events.router,
        projects.router,
        analytics.router,
        budgets.router,
        alerts.router,
        pricing.router,
        exports.router,
    ):
        application.include_router(api_router)
    return application


app = create_app()
