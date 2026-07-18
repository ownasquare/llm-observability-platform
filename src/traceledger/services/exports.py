"""Privacy-safe request metadata exports."""

from __future__ import annotations

import csv
import io
import unicodedata
from dataclasses import dataclass

from sqlalchemy.orm import Session

from traceledger.domain.analytics import AnalyticsFilters
from traceledger.services.analytics import list_requests

FORMULA_PREFIXES = ("=", "+", "-", "@")
REQUEST_EXPORT_LIMIT = 10_000


@dataclass(frozen=True, slots=True)
class RequestCsvExport:
    """CSV bytes and truthful bounds for one filtered request export."""

    content: str
    limit: int
    result_count: int
    truncated: bool


def safe_cell(value: object) -> str:
    rendered = "" if value is None else str(value)
    formula_candidate = rendered
    while formula_candidate and (
        formula_candidate[0].isspace() or unicodedata.category(formula_candidate[0]) in {"Cc", "Cf"}
    ):
        formula_candidate = formula_candidate[1:]
    if formula_candidate.startswith(FORMULA_PREFIXES):
        return f"'{rendered}"
    return rendered


def requests_csv(
    session: Session,
    filters: AnalyticsFilters,
    *,
    limit: int = REQUEST_EXPORT_LIMIT,
) -> RequestCsvExport:
    """Export bounded metadata without prompt/response content or secret configuration."""

    if limit < 1:
        raise ValueError("export limit must be positive")

    output = io.StringIO()
    fieldnames = [
        "request_id",
        "event_id",
        "started_at",
        "provider",
        "model",
        "operation",
        "environment",
        "feature",
        "status",
        "error_type",
        "input_tokens",
        "output_tokens",
        "total_tokens",
        "latency_ms",
        "effective_cost_microusd",
        "pricing_status",
        "quality_score",
        "feedback_score",
        "trace_id",
    ]
    writer = csv.DictWriter(output, fieldnames=fieldnames)
    writer.writeheader()
    exported = 0
    total = 0
    page = 1
    while exported < limit:
        batch = list_requests(session, filters, page=page, page_size=100)
        if page == 1:
            total = batch.total
        if not batch.items:
            break
        for item in batch.items[: limit - exported]:
            row = {
                "request_id": item.id,
                "event_id": item.event_id,
                "started_at": item.started_at.isoformat(),
                "provider": item.provider,
                "model": item.model,
                "operation": item.operation,
                "environment": item.environment,
                "feature": item.feature,
                "status": item.status,
                "error_type": item.error_type,
                "input_tokens": item.input_tokens,
                "output_tokens": item.output_tokens,
                "total_tokens": item.total_tokens,
                "latency_ms": item.latency_ms,
                "effective_cost_microusd": item.effective_cost_microusd,
                "pricing_status": item.pricing_status,
                "quality_score": item.quality_score,
                "feedback_score": item.feedback_score,
                "trace_id": item.trace_id,
            }
            writer.writerow({key: safe_cell(value) for key, value in row.items()})
            exported += 1
        if page >= batch.pages:
            break
        page += 1
    return RequestCsvExport(
        content=output.getvalue(),
        limit=limit,
        result_count=exported,
        truncated=total > exported,
    )
