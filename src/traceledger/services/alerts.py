"""Durable alert rules, incident lifecycle, and bounded delivery."""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy import case, func, select
from sqlalchemy.orm import Session
from sqlalchemy.sql.elements import ColumnElement

from traceledger.config import Settings
from traceledger.db.models import (
    AlertDelivery,
    AlertIncident,
    AlertRule,
    AuditEvent,
    Feedback,
    LLMRequest,
)
from traceledger.domain.alerts import (
    AlertDecision,
    AlertObservation,
    AlertRulePage,
    AlertRuleSpec,
    AlertRuleView,
    DeliveryPage,
    DeliveryView,
    IncidentPage,
    IncidentView,
    PageMetadata,
    evaluate_alert,
)
from traceledger.services.notifications import DeliveryResult, Notification, deliver
from traceledger.services.projects import NotFoundError, get_project


def _to_spec(record: AlertRule) -> AlertRuleSpec:
    config = record.configuration
    return AlertRuleSpec(
        name=record.name,
        metric=record.rule_type,
        threshold=float(config["threshold"]),
        operator=config.get("operator", "above"),
        window_minutes=record.window_minutes,
        minimum_samples=record.minimum_samples,
        cooldown_minutes=record.cooldown_minutes,
        baseline_multiplier=config.get("baseline_multiplier"),
        minimum_increase=config.get("minimum_increase"),
        channels=record.channels,
        enabled=record.enabled,
    )


def _to_view(record: AlertRule) -> AlertRuleView:
    spec = _to_spec(record)
    return AlertRuleView(
        id=record.id,
        project_id=record.project_id,
        name=record.name,
        metric=spec.metric,
        threshold=spec.threshold,
        operator=spec.operator,
        window_minutes=record.window_minutes,
        minimum_samples=record.minimum_samples,
        cooldown_minutes=record.cooldown_minutes,
        baseline_multiplier=spec.baseline_multiplier,
        minimum_increase=spec.minimum_increase,
        channels=record.channels,
        enabled=record.enabled,
        last_evaluated_at=record.last_evaluated_at,
        created_at=record.created_at,
        updated_at=record.updated_at,
    )


def create_rule(session: Session, project_id: UUID, spec: AlertRuleSpec) -> AlertRuleView:
    get_project(session, project_id)
    record = AlertRule(
        project_id=project_id,
        name=spec.name,
        rule_type=spec.metric,
        configuration={
            "threshold": spec.threshold,
            "operator": spec.operator,
            "baseline_multiplier": spec.baseline_multiplier,
            "minimum_increase": spec.minimum_increase,
        },
        window_minutes=spec.window_minutes,
        cooldown_minutes=spec.cooldown_minutes,
        minimum_samples=spec.minimum_samples,
        channels=spec.channels,
        enabled=spec.enabled,
    )
    session.add(record)
    session.flush()
    session.add(
        AuditEvent(
            project_id=project_id,
            action="alert_rule.created",
            actor_type="admin",
            details={"rule_id": str(record.id), "metric": spec.metric},
        )
    )
    return _to_view(record)


def _page_metadata(*, total: int, count: int, page: int, page_size: int) -> PageMetadata:
    return PageMetadata(
        total=total,
        count=count,
        page=page,
        page_size=page_size,
        pages=(total + page_size - 1) // page_size if total else 0,
        truncated=total > count,
    )


def _validate_page(page: int, page_size: int) -> None:
    if page < 1 or page_size < 1 or page_size > 200:
        raise ValueError("page must be positive and page_size must be between 1 and 200")


def list_rules(
    session: Session,
    project_id: UUID,
    *,
    page: int = 1,
    page_size: int = 50,
) -> AlertRulePage:
    get_project(session, project_id)
    _validate_page(page, page_size)
    total = int(
        session.scalar(
            select(func.count()).select_from(AlertRule).where(AlertRule.project_id == project_id)
        )
        or 0
    )
    records = session.scalars(
        select(AlertRule)
        .where(AlertRule.project_id == project_id)
        .order_by(AlertRule.created_at.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()
    items = [_to_view(record) for record in records]
    return AlertRulePage(
        items=items,
        metadata=_page_metadata(
            total=total,
            count=len(items),
            page=page,
            page_size=page_size,
        ),
    )


def set_rule_enabled(
    session: Session,
    project_id: UUID,
    rule_id: UUID,
    *,
    enabled: bool,
) -> AlertRuleView:
    record = session.scalar(
        select(AlertRule).where(AlertRule.id == rule_id, AlertRule.project_id == project_id)
    )
    if record is None:
        raise NotFoundError("alert rule not found")
    record.enabled = enabled
    if not enabled:
        recovered_at = datetime.now(UTC)
        active_incidents = session.scalars(
            select(AlertIncident).where(
                AlertIncident.rule_id == record.id,
                AlertIncident.status.in_(["open", "acknowledged"]),
            )
        ).all()
        for incident in active_incidents:
            incident.status = "recovered"
            incident.recovered_at = recovered_at
            incident.rationale = "rule_disabled"
    session.flush()
    return _to_view(record)


def _effective_cost_expression() -> ColumnElement[int]:
    return func.coalesce(
        LLMRequest.provider_cost_microusd,
        LLMRequest.calculated_cost_microusd,
        0,
    )


def _spend_baseline(
    session: Session,
    *,
    project_id: UUID,
    window_end: datetime,
    window_minutes: int,
) -> float | None:
    window = timedelta(minutes=window_minutes)
    buckets = case(
        *[
            (
                (
                    (LLMRequest.started_at >= window_end - window * (offset + 1))
                    & (LLMRequest.started_at < window_end - window * offset)
                ),
                offset,
            )
            for offset in range(1, 8)
        ]
    )
    statement = (
        select(
            buckets.label("baseline_bucket"),
            func.coalesce(func.sum(_effective_cost_expression()), 0).label("total_cost"),
        )
        .where(
            LLMRequest.project_id == project_id,
            LLMRequest.started_at >= window_end - window * 8,
            LLMRequest.started_at < window_end - window,
        )
        .group_by(buckets)
    )
    totals_by_bucket = {offset: 0.0 for offset in range(1, 8)}
    for bucket, total in session.execute(statement):
        if bucket is not None:
            totals_by_bucket[int(bucket)] = float(total or 0)
    totals = list(totals_by_bucket.values())
    if not any(totals):
        return None
    ordered = sorted(totals)
    return ordered[len(ordered) // 2]


def observe_rule(
    session: Session,
    record: AlertRule,
    *,
    now: datetime,
) -> AlertObservation:
    spec = _to_spec(record)
    start = now - timedelta(minutes=record.window_minutes)
    clauses = (
        LLMRequest.project_id == record.project_id,
        LLMRequest.started_at >= start,
        LLMRequest.started_at < now,
    )
    if spec.metric in {"total_cost_microusd", "spend_spike"}:
        sample_size, total = session.execute(
            select(
                func.count(LLMRequest.id),
                func.coalesce(func.sum(_effective_cost_expression()), 0),
            ).where(*clauses)
        ).one()
        sample_size = int(sample_size or 0)
        value = float(total or 0)
    elif spec.metric == "error_rate":
        sample_size, error_count = session.execute(
            select(
                func.count(LLMRequest.id),
                func.coalesce(
                    func.sum(case((LLMRequest.status == "error", 1), else_=0)),
                    0,
                ),
            ).where(*clauses)
        ).one()
        sample_size = int(sample_size or 0)
        value = float(error_count or 0) / sample_size if sample_size else 0.0
    elif spec.metric == "p95_latency_ms":
        base = (
            select(LLMRequest.latency_ms.label("latency"))
            .where(*clauses, LLMRequest.latency_ms.is_not(None))
            .subquery()
        )
        ranked = select(
            base.c.latency,
            func.row_number().over(order_by=base.c.latency).label("rank_number"),
            func.count().over().label("sample_count"),
        ).subquery()
        percentile, sample_size = session.execute(
            select(
                func.min(
                    case(
                        (
                            ranked.c.rank_number * 100 >= ranked.c.sample_count * 95,
                            ranked.c.latency,
                        )
                    )
                ),
                func.max(ranked.c.sample_count),
            )
        ).one()
        sample_size = int(sample_size or 0)
        value = float(percentile or 0)
    else:
        average, sample_size = session.execute(
            select(func.avg(Feedback.score), func.count(Feedback.id))
            .select_from(Feedback)
            .join(LLMRequest, LLMRequest.event_id == Feedback.event_id)
            .where(*clauses)
        ).one()
        sample_size = int(sample_size or 0)
        value = float(average or 0)
    baseline = (
        _spend_baseline(
            session,
            project_id=record.project_id,
            window_end=now,
            window_minutes=record.window_minutes,
        )
        if spec.metric == "spend_spike"
        else None
    )
    return AlertObservation(value=value, sample_size=sample_size, baseline_value=baseline)


def _open_incident(session: Session, rule_id: UUID) -> AlertIncident | None:
    return session.scalar(
        select(AlertIncident)
        .where(
            AlertIncident.rule_id == rule_id,
            AlertIncident.status.in_(["open", "acknowledged"]),
        )
        .order_by(AlertIncident.opened_at.desc())
        .limit(1)
    )


def _notification(record: AlertRule, incident: AlertIncident, *, recovered: bool) -> Notification:
    state = "Recovered" if recovered else "Alert opened"
    return Notification(
        subject=f"TraceLedger · {state}: {record.name}",
        body=(
            f"Project {record.project_id}\n"
            f"Metric {record.rule_type}\n"
            f"Observed {incident.observed_value:g}\n"
            f"Threshold {incident.threshold_value:g}\n"
            f"Samples {incident.sample_size}\n"
            f"Window {incident.window_start.isoformat()} to {incident.window_end.isoformat()}\n"
            "No prompt or response content is included."
        ),
    )


def _persist_delivery(
    session: Session,
    *,
    incident: AlertIncident,
    channel: str,
    attempt: int,
    result: DeliveryResult,
    now: datetime,
) -> None:
    session.add(
        AlertDelivery(
            incident_id=incident.id,
            channel=channel,
            attempt=attempt,
            status=result.status,
            response_classification=result.classification,
            sanitized_error=result.sanitized_error,
            attempted_at=now,
            delivered_at=now if result.status == "delivered" else None,
        )
    )


def deliver_incident(
    session: Session,
    settings: Settings,
    *,
    record: AlertRule,
    incident: AlertIncident,
    recovered: bool = False,
) -> None:
    notification = _notification(record, incident, recovered=recovered)
    existing_attempts = {
        channel: int(
            session.scalar(
                select(AlertDelivery.attempt)
                .where(
                    AlertDelivery.incident_id == incident.id,
                    AlertDelivery.channel == channel,
                )
                .order_by(AlertDelivery.attempt.desc())
                .limit(1)
            )
            or 0
        )
        for channel in record.channels
    }
    for channel in record.channels:
        for offset in range(1, settings.worker_delivery_attempts + 1):
            attempt = existing_attempts[channel] + offset
            result = deliver(settings, channel=channel, notification=notification)
            _persist_delivery(
                session,
                incident=incident,
                channel=channel,
                attempt=attempt,
                result=result,
                now=datetime.now(UTC),
            )
            if result.status != "failed":
                break
    # Make per-channel attempt numbers visible before a later delivery call in this transaction.
    session.flush()


def evaluate_rule(
    session: Session,
    settings: Settings,
    record: AlertRule,
    *,
    now: datetime | None = None,
    send_notifications: bool = True,
) -> AlertDecision:
    observed_at = (now or datetime.now(UTC)).astimezone(UTC)
    spec = _to_spec(record)
    observation = observe_rule(session, record, now=observed_at)
    decision = evaluate_alert(spec, observation)
    active = _open_incident(session, record.id)
    if decision.triggered and active is None:
        cooldown_start = observed_at - timedelta(minutes=record.cooldown_minutes)
        recent = session.scalar(
            select(AlertIncident)
            .where(
                AlertIncident.rule_id == record.id,
                AlertIncident.opened_at >= cooldown_start,
            )
            .order_by(AlertIncident.opened_at.desc())
            .limit(1)
        )
        if recent is None:
            window_start = observed_at - timedelta(minutes=record.window_minutes)
            fingerprint = hashlib.sha256(
                f"{record.id}:all:{window_start.isoformat()}".encode()
            ).hexdigest()
            active = AlertIncident(
                rule_id=record.id,
                project_id=record.project_id,
                fingerprint=fingerprint,
                status="open",
                observed_value=decision.observed_value,
                threshold_value=decision.threshold,
                sample_size=decision.sample_size,
                group_value=decision.group,
                rationale=decision.reason,
                window_start=window_start,
                window_end=observed_at,
                opened_at=observed_at,
            )
            session.add(active)
            session.flush()
            if send_notifications:
                deliver_incident(session, settings, record=record, incident=active)
    elif decision.triggered and active is not None:
        active.observed_value = decision.observed_value
        active.sample_size = decision.sample_size
        active.window_end = observed_at
        active.rationale = decision.reason
    elif not decision.triggered and active is not None:
        active.status = "recovered"
        active.recovered_at = observed_at
        active.rationale = decision.reason
        if send_notifications:
            deliver_incident(
                session,
                settings,
                record=record,
                incident=active,
                recovered=True,
            )
    record.last_evaluated_at = observed_at
    session.flush()
    return decision


def evaluate_all(
    session: Session,
    settings: Settings,
    *,
    now: datetime | None = None,
    send_notifications: bool = True,
) -> list[AlertDecision]:
    records = session.scalars(
        select(AlertRule).where(AlertRule.enabled.is_(True)).order_by(AlertRule.created_at)
    ).all()
    return [
        evaluate_rule(
            session,
            settings,
            record,
            now=now,
            send_notifications=send_notifications,
        )
        for record in records
    ]


def list_incidents(
    session: Session,
    project_id: UUID,
    *,
    page: int = 1,
    page_size: int = 50,
) -> IncidentPage:
    _validate_page(page, page_size)
    total = int(
        session.scalar(
            select(func.count())
            .select_from(AlertIncident)
            .where(AlertIncident.project_id == project_id)
        )
        or 0
    )
    records = session.scalars(
        select(AlertIncident)
        .where(AlertIncident.project_id == project_id)
        .order_by(AlertIncident.opened_at.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()
    items = [IncidentView.from_record(record) for record in records]
    return IncidentPage(
        items=items,
        metadata=_page_metadata(
            total=total,
            count=len(items),
            page=page,
            page_size=page_size,
        ),
    )


def acknowledge_incident(
    session: Session,
    project_id: UUID,
    incident_id: UUID,
) -> IncidentView:
    record = session.scalar(
        select(AlertIncident).where(
            AlertIncident.id == incident_id,
            AlertIncident.project_id == project_id,
        )
    )
    if record is None:
        raise NotFoundError("incident not found")
    if record.status == "open":
        record.status = "acknowledged"
        record.acknowledged_at = datetime.now(UTC)
    session.flush()
    return IncidentView.from_record(record)


def list_deliveries(
    session: Session,
    project_id: UUID,
    *,
    page: int = 1,
    page_size: int = 100,
) -> DeliveryPage:
    _validate_page(page, page_size)
    total = int(
        session.scalar(
            select(func.count())
            .select_from(AlertDelivery)
            .join(AlertIncident, AlertIncident.id == AlertDelivery.incident_id)
            .where(AlertIncident.project_id == project_id)
        )
        or 0
    )
    records = session.scalars(
        select(AlertDelivery)
        .join(AlertIncident, AlertIncident.id == AlertDelivery.incident_id)
        .where(AlertIncident.project_id == project_id)
        .order_by(AlertDelivery.attempted_at.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()
    items = [DeliveryView.from_record(record) for record in records]
    return DeliveryPage(
        items=items,
        metadata=_page_metadata(
            total=total,
            count=len(items),
            page=page,
            page_size=page_size,
        ),
    )


def test_channels(settings: Settings, spec: AlertRuleSpec) -> dict[str, DeliveryResult]:
    notification = Notification(
        subject=f"TraceLedger · Test: {spec.name}",
        body="This is a configuration test. No request content or customer data is included.",
    )
    return {
        channel: deliver(settings, channel=channel, notification=notification)
        for channel in spec.channels
    }
