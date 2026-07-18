"""Portable analytics queries with truthful missing-data semantics."""

from __future__ import annotations

import math
from collections import defaultdict
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from sqlalchemy import BigInteger, Select, case, cast, func, select
from sqlalchemy.orm import Session
from sqlalchemy.sql.elements import ColumnElement
from sqlalchemy.sql.selectable import Subquery

from traceledger.db.models import Feedback, LLMRequest, QualitySignal
from traceledger.domain.analytics import (
    AnalyticsFilters,
    BreakdownResponse,
    BreakdownRow,
    DimensionsResponse,
    OverviewMetrics,
    OverviewResponse,
    QualityMetric,
    QualitySource,
    RequestPage,
    RequestView,
    ResultMetadata,
    TimeSeriesPoint,
    TimeSeriesResponse,
)
from traceledger.services.projects import NotFoundError

CANONICAL_QUALITY_METRIC: QualityMetric = "task_success"
CANONICAL_QUALITY_SOURCE: QualitySource = "application"
CARDINALITY_DEFAULT_LIMIT = 100
CARDINALITY_MAX_LIMIT = 500
TIMESERIES_MAX_POINTS = 10_000
BUCKET_SPECS: dict[str, tuple[int, int]] = {
    "5m": (300, 0),
    "1h": (3_600, 0),
    "1d": (86_400, 0),
    # Unix epoch began on Thursday; shift weekly buckets to Monday.
    "1w": (604_800, 345_600),
}


def _filter_clauses(filters: AnalyticsFilters) -> tuple[ColumnElement[bool], ...]:
    clauses: list[ColumnElement[bool]] = [
        LLMRequest.started_at >= filters.start,
        LLMRequest.started_at < filters.end,
    ]
    for column, value in (
        (LLMRequest.project_id, filters.project_id),
        (LLMRequest.environment, filters.environment),
        (LLMRequest.provider, filters.provider),
        (LLMRequest.model, filters.model),
        (LLMRequest.feature, filters.feature),
        (LLMRequest.status, filters.status),
    ):
        if value is not None:
            clauses.append(column == value)
    return tuple(clauses)


def _filtered_query(filters: AnalyticsFilters) -> Select[tuple[LLMRequest]]:
    return select(LLMRequest).where(*_filter_clauses(filters))


def _effective_cost(row: LLMRequest) -> int | None:
    return (
        row.provider_cost_microusd
        if row.provider_cost_microusd is not None
        else row.calculated_cost_microusd
    )


def _effective_cost_expression() -> ColumnElement[int | None]:
    """Prefer invoice/provider cost while retaining calculated fallback cost."""

    return func.coalesce(
        LLMRequest.provider_cost_microusd,
        LLMRequest.calculated_cost_microusd,
    )


def _signal_aggregates(filters: AnalyticsFilters) -> tuple[Subquery, Subquery]:
    """Aggregate signals per event before joining to avoid row multiplication."""

    feedback = (
        select(
            Feedback.event_id.label("event_id"),
            func.sum(Feedback.score).label("score_sum"),
            func.count(Feedback.id).label("sample_count"),
        )
        .group_by(Feedback.event_id)
        .subquery()
    )
    quality = (
        select(
            QualitySignal.event_id.label("event_id"),
            func.sum(QualitySignal.score).label("score_sum"),
            func.count(QualitySignal.id).label("sample_count"),
        )
        .where(
            QualitySignal.metric == filters.quality_metric,
            QualitySignal.source == filters.quality_source,
        )
        .group_by(QualitySignal.event_id)
        .subquery()
    )
    return feedback, quality


def _nearest_rank_percentiles(
    session: Session,
    filters: AnalyticsFilters,
) -> tuple[int | None, int | None, int | None]:
    """Calculate portable nearest-rank percentiles without loading latency rows."""

    base = (
        select(LLMRequest.latency_ms.label("latency"))
        .where(*_filter_clauses(filters), LLMRequest.latency_ms.is_not(None))
        .subquery()
    )
    ranked = select(
        base.c.latency,
        func.row_number().over(order_by=base.c.latency).label("rank_number"),
        func.count().over().label("sample_count"),
    ).subquery()
    row = (
        session.execute(
            select(
                func.min(
                    case(
                        (
                            ranked.c.rank_number * 100 >= ranked.c.sample_count * 50,
                            ranked.c.latency,
                        )
                    )
                ).label("p50"),
                func.min(
                    case(
                        (
                            ranked.c.rank_number * 100 >= ranked.c.sample_count * 95,
                            ranked.c.latency,
                        )
                    )
                ).label("p95"),
                func.min(
                    case(
                        (
                            ranked.c.rank_number * 100 >= ranked.c.sample_count * 99,
                            ranked.c.latency,
                        )
                    )
                ).label("p99"),
            )
        )
        .mappings()
        .one()
    )

    def rounded(key: str) -> int | None:
        return round(float(row[key])) if row[key] is not None else None

    return rounded("p50"), rounded("p95"), rounded("p99")


def _feedback_by_event(
    session: Session,
    *,
    event_ids: list[UUID],
) -> dict[UUID, list[float]]:
    if not event_ids:
        return {}
    grouped: dict[UUID, list[float]] = defaultdict(list)
    for event_id, score in session.execute(
        select(Feedback.event_id, Feedback.score).where(Feedback.event_id.in_(event_ids))
    ):
        grouped[event_id].append(float(score))
    return grouped


def _quality_by_event(
    session: Session,
    *,
    event_ids: list[UUID],
    quality_metric: QualityMetric,
    quality_source: QualitySource,
) -> dict[UUID, list[float]]:
    if not event_ids:
        return {}
    grouped: dict[UUID, list[float]] = defaultdict(list)
    for event_id, score in session.execute(
        select(QualitySignal.event_id, QualitySignal.score).where(
            QualitySignal.event_id.in_(event_ids),
            QualitySignal.metric == quality_metric,
            QualitySignal.source == quality_source,
        )
    ):
        grouped[event_id].append(float(score))
    return grouped


def _summarize_filters(session: Session, filters: AnalyticsFilters) -> OverviewMetrics:
    """Summarize a window with SQL aggregates and database-side percentiles."""

    feedback, quality = _signal_aggregates(filters)
    effective_cost = _effective_cost_expression()
    row = (
        session.execute(
            select(
                func.count(LLMRequest.id).label("request_count"),
                func.sum(case((LLMRequest.status == "success", 1), else_=0)).label(
                    "successful_requests"
                ),
                func.sum(case((LLMRequest.status == "error", 1), else_=0)).label("error_count"),
                func.coalesce(func.sum(effective_cost), 0).label("total_cost_microusd"),
                func.avg(effective_cost).label("average_cost_microusd"),
                func.coalesce(func.sum(LLMRequest.input_tokens), 0).label("input_tokens"),
                func.coalesce(func.sum(LLMRequest.output_tokens), 0).label("output_tokens"),
                func.coalesce(func.sum(feedback.c.score_sum), 0.0).label("feedback_sum"),
                func.coalesce(func.sum(feedback.c.sample_count), 0).label("feedback_count"),
                func.coalesce(func.sum(quality.c.score_sum), 0.0).label("quality_sum"),
                func.coalesce(func.sum(quality.c.sample_count), 0).label("quality_count"),
                func.sum(case((LLMRequest.pricing_status == "unpriced", 1), else_=0)).label(
                    "unpriced_requests"
                ),
                func.coalesce(
                    func.sum(
                        case(
                            (LLMRequest.pricing_status == "unpriced", LLMRequest.total_tokens),
                            else_=0,
                        )
                    ),
                    0,
                ).label("unpriced_tokens"),
            )
            .select_from(LLMRequest)
            .outerjoin(feedback, feedback.c.event_id == LLMRequest.event_id)
            .outerjoin(quality, quality.c.event_id == LLMRequest.event_id)
            .where(*_filter_clauses(filters))
        )
        .mappings()
        .one()
    )
    p50, p95, p99 = _nearest_rank_percentiles(session, filters)
    request_count = int(row["request_count"] or 0)
    error_count = int(row["error_count"] or 0)
    feedback_count = int(row["feedback_count"] or 0)
    quality_count = int(row["quality_count"] or 0)
    return OverviewMetrics(
        request_count=request_count,
        successful_requests=int(row["successful_requests"] or 0),
        error_count=error_count,
        total_cost_microusd=int(row["total_cost_microusd"] or 0),
        average_cost_microusd=(
            round(float(row["average_cost_microusd"]))
            if row["average_cost_microusd"] is not None
            else None
        ),
        input_tokens=int(row["input_tokens"] or 0),
        output_tokens=int(row["output_tokens"] or 0),
        p50_latency_ms=p50,
        p95_latency_ms=p95,
        p99_latency_ms=p99,
        error_rate=error_count / request_count if request_count else None,
        feedback_score=(float(row["feedback_sum"]) / feedback_count if feedback_count else None),
        feedback_sample_size=feedback_count,
        quality_score=float(row["quality_sum"]) / quality_count if quality_count else None,
        quality_sample_size=quality_count,
        unpriced_requests=int(row["unpriced_requests"] or 0),
        unpriced_tokens=int(row["unpriced_tokens"] or 0),
    )


def _relative_change(current: float | int | None, previous: float | int | None) -> float | None:
    if current is None or previous is None or previous == 0:
        return None
    return (float(current) - float(previous)) / abs(float(previous))


def overview(session: Session, filters: AnalyticsFilters) -> OverviewResponse:
    current = _summarize_filters(session, filters)
    duration = filters.end - filters.start
    previous_filters = filters.model_copy(
        update={"start": filters.start - duration, "end": filters.start}
    )
    previous = _summarize_filters(session, previous_filters)
    changes = {
        "request_count": _relative_change(current.request_count, previous.request_count),
        "total_cost_microusd": _relative_change(
            current.total_cost_microusd, previous.total_cost_microusd
        ),
        "p95_latency_ms": _relative_change(current.p95_latency_ms, previous.p95_latency_ms),
        "error_rate": _relative_change(current.error_rate, previous.error_rate),
        "feedback_score": _relative_change(current.feedback_score, previous.feedback_score),
    }
    return OverviewResponse(
        generated_at=datetime.now(UTC),
        start=filters.start,
        end=filters.end,
        current=current,
        previous=previous,
        changes=changes,
    )


def _bucket_epoch_expression(session: Session, bucket: str) -> ColumnElement[int]:
    seconds, offset = BUCKET_SPECS[bucket]
    dialect = session.get_bind().dialect.name
    epoch: ColumnElement[Any]
    bucket_index: ColumnElement[Any]
    if dialect == "sqlite":
        epoch = cast(func.strftime("%s", LLMRequest.started_at), BigInteger)
        bucket_index = cast(func.floor((epoch - offset) / seconds), BigInteger)
    else:
        epoch = func.extract("epoch", LLMRequest.started_at)
        bucket_index = cast(func.floor((epoch - offset) / seconds), BigInteger)
    return cast(bucket_index * seconds + offset, BigInteger)


def _grouped_p95(
    session: Session,
    filters: AnalyticsFilters,
    group_expression: ColumnElement[Any],
    *,
    allowed_values: list[Any] | None = None,
) -> dict[Any, int | None]:
    if allowed_values == []:
        return {}
    clauses = [*_filter_clauses(filters), LLMRequest.latency_ms.is_not(None)]
    if allowed_values is not None:
        clauses.append(group_expression.in_(allowed_values))
    base = (
        select(
            group_expression.label("group_value"),
            LLMRequest.latency_ms.label("latency"),
        )
        .where(*clauses)
        .subquery()
    )
    ranked = select(
        base.c.group_value,
        base.c.latency,
        func.row_number()
        .over(partition_by=base.c.group_value, order_by=base.c.latency)
        .label("rank_number"),
        func.count().over(partition_by=base.c.group_value).label("sample_count"),
    ).subquery()
    statement = select(
        ranked.c.group_value,
        func.min(
            case(
                (
                    ranked.c.rank_number * 100 >= ranked.c.sample_count * 95,
                    ranked.c.latency,
                )
            )
        ).label("p95"),
    ).group_by(ranked.c.group_value)
    return {
        group_value: round(float(value)) if value is not None else None
        for group_value, value in session.execute(statement)
    }


def timeseries_point_count(filters: AnalyticsFilters) -> int:
    """Return the exact number of aligned buckets a half-open window can touch."""

    seconds, offset = BUCKET_SPECS[filters.bucket]
    microseconds_per_second = 1_000_000
    bucket_width = seconds * microseconds_per_second
    bucket_offset = offset * microseconds_per_second
    epoch = datetime(1970, 1, 1, tzinfo=UTC)

    def epoch_microseconds(value: datetime) -> int:
        delta = value.astimezone(UTC) - epoch
        return (delta.days * 86_400 + delta.seconds) * microseconds_per_second + delta.microseconds

    start = epoch_microseconds(filters.start)
    end = epoch_microseconds(filters.end)
    first_bucket = (start - bucket_offset) // bucket_width
    last_bucket = (end - 1 - bucket_offset) // bucket_width
    return last_bucket - first_bucket + 1


def timeseries(session: Session, filters: AnalyticsFilters) -> TimeSeriesResponse:
    point_count = timeseries_point_count(filters)
    if point_count > TIMESERIES_MAX_POINTS:
        raise ValueError(
            f"time-series query can span at most {TIMESERIES_MAX_POINTS:,} points; "
            f"the {filters.bucket} bucket would span {point_count:,}. Use a larger bucket "
            "or a shorter time range."
        )
    bucket_epoch = _bucket_epoch_expression(session, filters.bucket)
    feedback, quality = _signal_aggregates(filters)
    effective_cost = _effective_cost_expression()
    statement = (
        select(
            bucket_epoch.label("bucket_epoch"),
            func.count(LLMRequest.id).label("request_count"),
            func.sum(case((LLMRequest.status == "success", 1), else_=0)).label(
                "successful_requests"
            ),
            func.sum(case((LLMRequest.status == "error", 1), else_=0)).label("error_count"),
            func.coalesce(func.sum(effective_cost), 0).label("total_cost_microusd"),
            func.coalesce(func.sum(LLMRequest.total_tokens), 0).label("total_tokens"),
            func.coalesce(func.sum(feedback.c.score_sum), 0.0).label("feedback_sum"),
            func.coalesce(func.sum(feedback.c.sample_count), 0).label("feedback_count"),
            func.coalesce(func.sum(quality.c.score_sum), 0.0).label("quality_sum"),
            func.coalesce(func.sum(quality.c.sample_count), 0).label("quality_count"),
            func.sum(case((LLMRequest.pricing_status == "unpriced", 1), else_=0)).label(
                "unpriced_requests"
            ),
        )
        .select_from(LLMRequest)
        .outerjoin(feedback, feedback.c.event_id == LLMRequest.event_id)
        .outerjoin(quality, quality.c.event_id == LLMRequest.event_id)
        .where(*_filter_clauses(filters))
        .group_by(bucket_epoch)
        .order_by(bucket_epoch)
    )
    p95_by_bucket = _grouped_p95(session, filters, bucket_epoch)
    points: list[TimeSeriesPoint] = []
    for row in session.execute(statement).mappings():
        epoch = int(row["bucket_epoch"])
        feedback_count = int(row["feedback_count"] or 0)
        quality_count = int(row["quality_count"] or 0)
        points.append(
            TimeSeriesPoint(
                bucket=datetime.fromtimestamp(epoch, tz=UTC),
                request_count=int(row["request_count"] or 0),
                successful_requests=int(row["successful_requests"] or 0),
                error_count=int(row["error_count"] or 0),
                total_cost_microusd=int(row["total_cost_microusd"] or 0),
                total_tokens=int(row["total_tokens"] or 0),
                p95_latency_ms=p95_by_bucket.get(epoch),
                feedback_score=(
                    float(row["feedback_sum"]) / feedback_count if feedback_count else None
                ),
                feedback_sample_size=feedback_count,
                quality_score=(
                    float(row["quality_sum"]) / quality_count if quality_count else None
                ),
                quality_sample_size=quality_count,
                unpriced_requests=int(row["unpriced_requests"] or 0),
            )
        )
    return TimeSeriesResponse(
        start=filters.start,
        end=filters.end,
        bucket=filters.bucket,
        points=points,
    )


def breakdown(
    session: Session,
    filters: AnalyticsFilters,
    *,
    dimension: str,
    limit: int = CARDINALITY_DEFAULT_LIMIT,
) -> BreakdownResponse:
    allowed = {"provider", "model", "environment", "feature", "status", "operation"}
    if dimension not in allowed:
        raise ValueError(f"dimension must be one of {', '.join(sorted(allowed))}")
    if limit < 1 or limit > CARDINALITY_MAX_LIMIT:
        raise ValueError(f"limit must be between 1 and {CARDINALITY_MAX_LIMIT}")
    dimension_column = getattr(LLMRequest, dimension)
    dimension_value = func.coalesce(func.nullif(dimension_column, ""), "Unspecified")
    feedback, quality = _signal_aggregates(filters)
    effective_cost = _effective_cost_expression()
    total_cost = func.coalesce(func.sum(effective_cost), 0)
    request_count_aggregate = func.count(LLMRequest.id)
    statement = (
        select(
            dimension_value.label("dimension_value"),
            request_count_aggregate.label("request_count"),
            total_cost.label("total_cost_microusd"),
            func.coalesce(func.sum(LLMRequest.total_tokens), 0).label("total_tokens"),
            func.sum(case((LLMRequest.status == "error", 1), else_=0)).label("error_count"),
            func.coalesce(func.sum(feedback.c.score_sum), 0.0).label("feedback_sum"),
            func.coalesce(func.sum(feedback.c.sample_count), 0).label("feedback_count"),
            func.coalesce(func.sum(quality.c.score_sum), 0.0).label("quality_sum"),
            func.coalesce(func.sum(quality.c.sample_count), 0).label("quality_count"),
        )
        .select_from(LLMRequest)
        .outerjoin(feedback, feedback.c.event_id == LLMRequest.event_id)
        .outerjoin(quality, quality.c.event_id == LLMRequest.event_id)
        .where(*_filter_clauses(filters))
        .group_by(dimension_value)
        .order_by(total_cost.desc(), request_count_aggregate.desc(), dimension_value.asc())
        .limit(limit + 1)
    )
    rows = list(session.execute(statement).mappings())
    truncated = len(rows) > limit
    returned_rows = rows[:limit]
    returned_values = [str(row["dimension_value"]) for row in returned_rows]
    p95_by_dimension = _grouped_p95(
        session,
        filters,
        dimension_value,
        allowed_values=returned_values,
    )
    result: list[BreakdownRow] = []
    for row in returned_rows:
        value = str(row["dimension_value"])
        request_count = int(row["request_count"] or 0)
        error_count = int(row["error_count"] or 0)
        feedback_count = int(row["feedback_count"] or 0)
        quality_count = int(row["quality_count"] or 0)
        result.append(
            BreakdownRow(
                dimension=dimension,
                value=value,
                request_count=request_count,
                total_cost_microusd=int(row["total_cost_microusd"] or 0),
                total_tokens=int(row["total_tokens"] or 0),
                error_rate=error_count / request_count if request_count else None,
                p95_latency_ms=p95_by_dimension.get(value),
                feedback_score=(
                    float(row["feedback_sum"]) / feedback_count if feedback_count else None
                ),
                feedback_sample_size=feedback_count,
                quality_score=(
                    float(row["quality_sum"]) / quality_count if quality_count else None
                ),
                quality_sample_size=quality_count,
            )
        )
    return BreakdownResponse(
        dimension=dimension,
        rows=result,
        metadata=ResultMetadata(limit=limit, count=len(result), truncated=truncated),
    )


def _request_views(
    session: Session,
    rows: list[LLMRequest],
    *,
    quality_metric: QualityMetric,
    quality_source: QualitySource,
) -> list[RequestView]:
    event_ids = [row.event_id for row in rows]
    feedback = _feedback_by_event(session, event_ids=event_ids)
    quality = _quality_by_event(
        session,
        event_ids=event_ids,
        quality_metric=quality_metric,
        quality_source=quality_source,
    )
    result: list[RequestView] = []
    for row in rows:
        feedback_values = feedback.get(row.event_id, [])
        quality_values = quality.get(row.event_id, [])
        result.append(
            RequestView(
                id=row.id,
                event_id=row.event_id,
                project_id=row.project_id,
                started_at=row.started_at,
                ended_at=row.ended_at,
                provider=row.provider,
                model=row.model,
                operation=row.operation,
                environment=row.environment,
                feature=row.feature,
                team=row.team,
                status=row.status,
                error_type=row.error_category,
                input_tokens=row.input_tokens,
                output_tokens=row.output_tokens,
                cached_input_tokens=row.cached_input_tokens,
                reasoning_tokens=row.reasoning_tokens,
                total_tokens=row.total_tokens,
                latency_ms=round(row.latency_ms) if row.latency_ms is not None else None,
                time_to_first_token_ms=round(row.ttft_ms) if row.ttft_ms is not None else None,
                calculated_cost_microusd=row.calculated_cost_microusd,
                provider_cost_microusd=row.provider_cost_microusd,
                effective_cost_microusd=_effective_cost(row),
                pricing_status=row.pricing_status,
                pricing_rate_id=row.pricing_rate_id,
                trace_id=row.trace_id,
                span_id=row.span_id,
                parent_span_id=row.parent_span_id,
                session_hash=row.session_hash,
                user_hash=row.user_hash,
                prompt_hash=row.prompt_hash,
                response_hash=row.response_hash,
                tags=row.tags,
                quality_metric=quality_metric,
                quality_source=quality_source,
                quality_score=(
                    sum(quality_values) / len(quality_values) if quality_values else None
                ),
                quality_sample_size=len(quality_values),
                feedback_score=(
                    sum(feedback_values) / len(feedback_values) if feedback_values else None
                ),
                feedback_sample_size=len(feedback_values),
            )
        )
    return result


def list_requests(
    session: Session,
    filters: AnalyticsFilters,
    *,
    page: int = 1,
    page_size: int = 50,
) -> RequestPage:
    if page < 1 or page_size < 1 or page_size > 100:
        raise ValueError("page must be positive and page_size must be between 1 and 100")
    base = _filtered_query(filters)
    total = int(session.scalar(select(func.count()).select_from(base.subquery())) or 0)
    rows = list(
        session.scalars(
            base.order_by(LLMRequest.started_at.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        ).all()
    )
    return RequestPage(
        items=_request_views(
            session,
            rows,
            quality_metric=filters.quality_metric,
            quality_source=filters.quality_source,
        ),
        total=total,
        page=page,
        page_size=page_size,
        pages=math.ceil(total / page_size) if total else 0,
    )


def get_request(session: Session, request_id: UUID) -> RequestView:
    row = session.scalar(select(LLMRequest).where(LLMRequest.id == request_id).limit(1))
    if row is None:
        raise NotFoundError("request not found")
    return _request_views(
        session,
        [row],
        quality_metric=CANONICAL_QUALITY_METRIC,
        quality_source=CANONICAL_QUALITY_SOURCE,
    )[0]


def dimensions(
    session: Session,
    filters: AnalyticsFilters,
    *,
    limit: int = CARDINALITY_DEFAULT_LIMIT,
) -> DimensionsResponse:
    if limit < 1 or limit > CARDINALITY_MAX_LIMIT:
        raise ValueError(f"limit must be between 1 and {CARDINALITY_MAX_LIMIT}")

    def values(attribute: str) -> tuple[list[str], ResultMetadata]:
        column = getattr(LLMRequest, attribute)
        request_count = func.count(LLMRequest.id)
        statement = (
            select(column, request_count.label("request_count"))
            .where(*_filter_clauses(filters), column.is_not(None), column != "")
            .group_by(column)
            .order_by(request_count.desc(), column.asc())
            .limit(limit + 1)
        )
        rows = list(session.execute(statement))
        truncated = len(rows) > limit
        items = [str(value) for value, _count in rows[:limit]]
        return items, ResultMetadata(limit=limit, count=len(items), truncated=truncated)

    providers, provider_metadata = values("provider")
    models, model_metadata = values("model")
    environments, environment_metadata = values("environment")
    features, feature_metadata = values("feature")
    statuses, status_metadata = values("status")

    return DimensionsResponse(
        providers=providers,
        models=models,
        environments=environments,
        features=features,
        statuses=statuses,
        metadata={
            "providers": provider_metadata,
            "models": model_metadata,
            "environments": environment_metadata,
            "features": feature_metadata,
            "statuses": status_metadata,
        },
    )


def model_comparison(
    session: Session,
    filters: AnalyticsFilters,
    *,
    limit: int = CARDINALITY_DEFAULT_LIMIT,
) -> BreakdownResponse:
    return breakdown(session, filters, dimension="model", limit=limit)


QUALITY_COST_DEFAULT_LIMIT = 500
QUALITY_COST_MAX_LIMIT = 1_000


@dataclass(frozen=True, slots=True)
class QualityCostPage:
    """A bounded scatter-plot result while the public body remains list-compatible."""

    items: list[dict[str, Any]]
    limit: int
    truncated: bool


def quality_cost_page(
    session: Session,
    filters: AnalyticsFilters,
    *,
    limit: int = QUALITY_COST_DEFAULT_LIMIT,
) -> QualityCostPage:
    if limit < 1 or limit > QUALITY_COST_MAX_LIMIT:
        raise ValueError(f"limit must be between 1 and {QUALITY_COST_MAX_LIMIT}")
    feedback, quality = _signal_aggregates(filters)
    effective_cost = _effective_cost_expression()
    feedback_count = func.coalesce(feedback.c.sample_count, 0)
    quality_count = func.coalesce(quality.c.sample_count, 0)
    statement = (
        select(
            LLMRequest.id.label("request_id"),
            LLMRequest.provider,
            LLMRequest.model,
            LLMRequest.feature,
            effective_cost.label("effective_cost_microusd"),
            quality.c.score_sum.label("quality_sum"),
            quality_count.label("quality_count"),
            feedback.c.score_sum.label("feedback_sum"),
            feedback_count.label("feedback_count"),
        )
        .select_from(LLMRequest)
        .outerjoin(feedback, feedback.c.event_id == LLMRequest.event_id)
        .outerjoin(quality, quality.c.event_id == LLMRequest.event_id)
        .where(
            *_filter_clauses(filters),
            (quality_count > 0) | (feedback_count > 0),
        )
        .order_by(LLMRequest.started_at.desc(), LLMRequest.id.desc())
        .limit(limit + 1)
    )
    rows = list(session.execute(statement).mappings())
    truncated = len(rows) > limit
    items: list[dict[str, Any]] = []
    for row in rows[:limit]:
        quality_samples = int(row["quality_count"] or 0)
        feedback_samples = int(row["feedback_count"] or 0)
        items.append(
            {
                "request_id": str(row["request_id"]),
                "provider": str(row["provider"]),
                "model": str(row["model"]),
                "feature": row["feature"],
                "effective_cost_microusd": (
                    int(row["effective_cost_microusd"])
                    if row["effective_cost_microusd"] is not None
                    else None
                ),
                "quality_metric": filters.quality_metric,
                "quality_source": filters.quality_source,
                "quality_score": (
                    float(row["quality_sum"]) / quality_samples if quality_samples else None
                ),
                "quality_sample_size": quality_samples,
                "feedback_score": (
                    float(row["feedback_sum"]) / feedback_samples if feedback_samples else None
                ),
                "feedback_sample_size": feedback_samples,
            }
        )
    return QualityCostPage(items=items, limit=limit, truncated=truncated)


def quality_cost(
    session: Session,
    filters: AnalyticsFilters,
    *,
    limit: int = QUALITY_COST_DEFAULT_LIMIT,
) -> list[dict[str, Any]]:
    return quality_cost_page(session, filters, limit=limit).items
