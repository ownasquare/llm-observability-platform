from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from traceledger.config import Settings
from traceledger.db.models import AlertIncident, AlertRule
from traceledger.db.session import create_database
from traceledger.domain.alerts import AlertRuleSpec
from traceledger.domain.events import LLMEventCreate, TokenUsage
from traceledger.services.alerts import (
    acknowledge_incident,
    create_rule,
    deliver_incident,
    evaluate_rule,
    list_deliveries,
    list_incidents,
    list_rules,
    set_rule_enabled,
)
from traceledger.services.ingestion import ingest_event
from traceledger.services.notifications import DeliveryResult
from traceledger.services.pricing import load_catalog, sync_catalog
from traceledger.services.projects import ensure_demo_workspace
from traceledger.worker import runner
from traceledger.worker.runner import AlertWorker


class CaptureLogger:
    def __init__(self) -> None:
        self.events: list[tuple[str, dict[str, Any]]] = []

    def debug(self, event: str, **values: Any) -> None:
        self.events.append((event, values))

    def info(self, event: str, **values: Any) -> None:
        self.events.append((event, values))

    def error(self, event: str, **values: Any) -> None:
        self.events.append((event, values))


def test_incident_opens_acknowledges_and_recovers() -> None:
    settings = Settings(environment="test", database_url="sqlite:///:memory:", _env_file=None)
    database = create_database(settings.database_url)
    database.create_schema()
    now = datetime(2026, 7, 18, 18, tzinfo=UTC)
    try:
        with database.session() as session:
            _, project = ensure_demo_workspace(session)
            sync_catalog(session, load_catalog())
            ingest_event(
                session,
                project_id=project.id,
                settings=settings,
                now=now,
                event=LLMEventCreate(
                    started_at=now - timedelta(minutes=10),
                    provider="openai",
                    model="gpt-4.1-mini",
                    usage=TokenUsage(input_tokens=10_000, output_tokens=2_000),
                ),
            )
            view = create_rule(
                session,
                project.id,
                AlertRuleSpec(
                    name="Known spend",
                    metric="total_cost_microusd",
                    threshold=1,
                    minimum_samples=1,
                ),
            )
            record = session.get(AlertRule, view.id)
            assert record is not None
            decision = evaluate_rule(
                session,
                settings,
                record,
                now=now,
                send_notifications=False,
            )

            assert decision.triggered is True
            incident = list_incidents(session, project.id).items[0]
            assert incident.status == "open"
            assert acknowledge_incident(session, project.id, incident.id).status == "acknowledged"

            recovered = evaluate_rule(
                session,
                settings,
                record,
                now=now + timedelta(hours=2),
                send_notifications=False,
            )
            assert recovered.reason == "insufficient_samples"
            assert list_incidents(session, project.id).items[0].status == "recovered"
    finally:
        database.dispose()


def test_worker_runs_single_sqlite_evaluation_cycle(monkeypatch: pytest.MonkeyPatch) -> None:
    settings = Settings(environment="test", database_url="sqlite:///:memory:", _env_file=None)
    database = create_database(settings.database_url)
    database.create_schema()
    try:
        logger = CaptureLogger()
        monkeypatch.setattr("traceledger.worker.runner.structlog.get_logger", lambda _name: logger)
        worker = AlertWorker(database, settings)
        assert worker.run_once(send_notifications=False) == []
        assert [event for event, _ in logger.events] == [
            "alert_worker_lock_acquired",
            "alert_worker_cycle_complete",
        ]
    finally:
        database.dispose()


def test_worker_logs_lock_contention_and_sanitized_cycle_errors(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = Settings(environment="test", database_url="sqlite:///:memory:", _env_file=None)
    database = create_database(settings.database_url)
    database.create_schema()
    logger = CaptureLogger()
    monkeypatch.setattr("traceledger.worker.runner.structlog.get_logger", lambda _name: logger)
    worker = AlertWorker(database, settings)
    try:
        assert runner._sqlite_lock.acquire(blocking=False)
        assert worker.run_once(send_notifications=False) == []
        runner._sqlite_lock.release()

        def fail_cycle(*_args: object, **_kwargs: object) -> list[object]:
            raise RuntimeError("sensitive provider detail")

        monkeypatch.setattr("traceledger.worker.runner.evaluate_all", fail_cycle)
        with pytest.raises(RuntimeError, match="sensitive provider detail"):
            worker.run_once(send_notifications=False)

        assert "alert_worker_lock_unavailable" in [event for event, _ in logger.events]
        failed = next(
            values for event, values in logger.events if event == "alert_worker_cycle_failed"
        )
        assert failed["error_type"] == "RuntimeError"
        assert "sensitive provider detail" not in str(logger.events)
    finally:
        if runner._sqlite_lock.locked():
            runner._sqlite_lock.release()
        database.dispose()


def test_disabling_rule_recovers_acknowledged_incident() -> None:
    settings = Settings(environment="test", database_url="sqlite:///:memory:", _env_file=None)
    database = create_database(settings.database_url)
    database.create_schema()
    now = datetime(2026, 7, 18, 18, tzinfo=UTC)
    try:
        with database.session() as session:
            _, project = ensure_demo_workspace(session)
            sync_catalog(session, load_catalog())
            ingest_event(
                session,
                project_id=project.id,
                settings=settings,
                now=now,
                event=LLMEventCreate(
                    started_at=now - timedelta(minutes=10),
                    provider="openai",
                    model="gpt-4.1-mini",
                    usage=TokenUsage(input_tokens=10_000, output_tokens=2_000),
                ),
            )
            view = create_rule(
                session,
                project.id,
                AlertRuleSpec(
                    name="Disable lifecycle",
                    metric="total_cost_microusd",
                    threshold=1,
                    minimum_samples=1,
                ),
            )
            record = session.get(AlertRule, view.id)
            assert record is not None
            assert evaluate_rule(
                session,
                settings,
                record,
                now=now,
                send_notifications=False,
            ).triggered
            incident = list_incidents(session, project.id).items[0]
            assert acknowledge_incident(session, project.id, incident.id).status == "acknowledged"

            disabled = set_rule_enabled(session, project.id, view.id, enabled=False)
            recovered = list_incidents(session, project.id).items[0]

            assert disabled.enabled is False
            assert recovered.status == "recovered"
            assert recovered.rationale == "rule_disabled"
            assert recovered.recovered_at is not None
    finally:
        database.dispose()


def test_multi_channel_delivery_attempts_remain_unique_and_paginated(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = Settings(
        environment="test",
        database_url="sqlite:///:memory:",
        worker_delivery_attempts=1,
        _env_file=None,
    )
    database = create_database(settings.database_url)
    database.create_schema()
    now = datetime(2026, 7, 18, 18, tzinfo=UTC)
    delivered_channels: list[str] = []

    def successful_delivery(
        _settings: Settings,
        *,
        channel: str,
        notification: object,
    ) -> DeliveryResult:
        del notification
        delivered_channels.append(channel)
        return DeliveryResult(status="delivered", classification="accepted")

    monkeypatch.setattr("traceledger.services.alerts.deliver", successful_delivery)
    try:
        with database.session() as session:
            _, project = ensure_demo_workspace(session)
            sync_catalog(session, load_catalog())
            ingest_event(
                session,
                project_id=project.id,
                settings=settings,
                now=now,
                event=LLMEventCreate(
                    started_at=now - timedelta(minutes=10),
                    provider="openai",
                    model="gpt-4.1-mini",
                    usage=TokenUsage(input_tokens=10_000, output_tokens=2_000),
                ),
            )
            view = create_rule(
                session,
                project.id,
                AlertRuleSpec(
                    name="Delivery attempts",
                    metric="total_cost_microusd",
                    threshold=1,
                    minimum_samples=1,
                    channels=["email", "slack"],
                ),
            )
            record = session.get(AlertRule, view.id)
            assert record is not None
            evaluate_rule(
                session,
                settings,
                record,
                now=now,
                send_notifications=False,
            )
            incident_view = list_incidents(session, project.id).items[0]
            incident = session.get(AlertIncident, incident_view.id)
            assert incident is not None

            deliver_incident(session, settings, record=record, incident=incident)
            deliver_incident(session, settings, record=record, incident=incident)
            first_page = list_deliveries(session, project.id, page=1, page_size=2)
            second_page = list_deliveries(session, project.id, page=2, page_size=2)

            assert delivered_channels == ["email", "slack", "email", "slack"]
            assert first_page.metadata.model_dump() == {
                "total": 4,
                "count": 2,
                "page": 1,
                "page_size": 2,
                "pages": 2,
                "truncated": True,
            }
            assert second_page.metadata.total == 4
            assert second_page.metadata.count == 2
            assert sorted(
                (delivery.channel, delivery.attempt)
                for delivery in [*first_page.items, *second_page.items]
            ) == [("email", 1), ("email", 2), ("slack", 1), ("slack", 2)]
    finally:
        database.dispose()


def test_rule_reads_are_bounded_and_paginated() -> None:
    settings = Settings(environment="test", database_url="sqlite:///:memory:", _env_file=None)
    database = create_database(settings.database_url)
    database.create_schema()
    try:
        with database.session() as session:
            _, project = ensure_demo_workspace(session)
            for index in range(3):
                create_rule(
                    session,
                    project.id,
                    AlertRuleSpec(
                        name=f"Rule {index}",
                        metric="error_rate",
                        threshold=0.1,
                    ),
                )

            first_page = list_rules(session, project.id, page=1, page_size=2)
            second_page = list_rules(session, project.id, page=2, page_size=2)

            assert first_page.metadata.total == 3
            assert first_page.metadata.count == 2
            assert first_page.metadata.pages == 2
            assert first_page.metadata.truncated is True
            assert second_page.metadata.count == 1
            assert second_page.metadata.total == 3
    finally:
        database.dispose()
