"""Shared privacy-safe structured logging configuration."""

from __future__ import annotations

import logging

import structlog
from structlog.typing import Processor

from traceledger.config import Settings


def configure_logging(settings: Settings) -> None:
    """Apply the validated application level to stdlib, Uvicorn, and structlog."""

    level = getattr(logging, settings.log_level)
    logging.getLogger().setLevel(level)
    for logger_name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
        logging.getLogger(logger_name).setLevel(level)

    processors: list[Processor] = [
        structlog.contextvars.merge_contextvars,
        structlog.processors.add_log_level,
        structlog.processors.TimeStamper(fmt="iso", utc=True),
        structlog.processors.JSONRenderer()
        if settings.json_logs
        else structlog.dev.ConsoleRenderer(colors=False),
    ]
    structlog.configure(
        processors=processors,
        wrapper_class=structlog.make_filtering_bound_logger(level),
        cache_logger_on_first_use=False,
    )
