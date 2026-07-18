from __future__ import annotations

import json

import structlog

from traceledger.config import Settings
from traceledger.logging import configure_logging


def test_structured_logging_honors_the_validated_level(capsys) -> None:  # type: ignore[no-untyped-def]
    configure_logging(Settings(log_level="WARNING", json_logs=True, _env_file=None))
    logger = structlog.get_logger("traceledger.test")

    logger.info("filtered_event")
    logger.warning("visible_event", safe_count=2)
    lines = capsys.readouterr().out.splitlines()

    assert len(lines) == 1
    payload = json.loads(lines[0])
    assert payload["event"] == "visible_event"
    assert payload["safe_count"] == 2
    assert payload["level"] == "warning"

    configure_logging(Settings(_env_file=None))
