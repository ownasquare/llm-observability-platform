"""Deterministic dashboard fixtures with no live HTTP dependency."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID

import pytest
from streamlit.testing.v1 import AppTest

from traceledger.dashboard.client import (
    DashboardApiError,
    PricingRateView,
    QualityCostPoint,
    QualityCostResult,
    QueryValue,
)
from traceledger.domain.alerts import (
    AlertRulePage,
    AlertRuleView,
    DeliveryPage,
    DeliveryView,
    IncidentPage,
    IncidentView,
    PageMetadata,
)
from traceledger.domain.analytics import (
    BreakdownResponse,
    DimensionName,
    DimensionsResponse,
    OverviewMetrics,
    OverviewResponse,
    RequestPage,
    RequestView,
    ResultMetadata,
    TimeSeriesPoint,
    TimeSeriesResponse,
)
from traceledger.domain.projects import APIKeyCreated, APIKeyView, BudgetView, ProjectView

PROJECT_ID = UUID("11111111-1111-4111-8111-111111111111")
REQUEST_ID = UUID("33333333-3333-4333-8333-333333333333")
EVENT_ID = UUID("44444444-4444-4444-8444-444444444444")
RULE_ID = UUID("55555555-5555-4555-8555-555555555555")
INCIDENT_ID = UUID("66666666-6666-4666-8666-666666666666")
KEY_ID = UUID("77777777-7777-4777-8777-777777777777")
NOW = datetime(2026, 7, 18, 12, 0, tzinfo=UTC)


def project_record() -> ProjectView:
    return ProjectView(
        id=PROJECT_ID,
        workspace_id=UUID("22222222-2222-4222-8222-222222222222"),
        name="Customer support",
        slug="customer-support",
        description="Production support assistant",
        created_at=NOW - timedelta(days=90),
        archived_at=None,
    )


def overview_record(*, requests: int = 120, unpriced: int = 3) -> OverviewResponse:
    current = OverviewMetrics(
        request_count=requests,
        successful_requests=max(0, requests - 6),
        error_count=6 if requests else 0,
        total_cost_microusd=12_500_000,
        average_cost_microusd=104_167 if requests else None,
        input_tokens=480_000,
        output_tokens=125_000,
        p50_latency_ms=410,
        p95_latency_ms=1_240,
        p99_latency_ms=1_820,
        error_rate=0.05 if requests else None,
        feedback_score=0.84 if requests else None,
        feedback_sample_size=32 if requests else 0,
        unpriced_requests=unpriced,
        unpriced_tokens=9_000 if unpriced else 0,
    )
    previous = current.model_copy(update={"request_count": 100, "total_cost_microusd": 10_000_000})
    return OverviewResponse(
        generated_at=NOW,
        start=NOW - timedelta(days=7),
        end=NOW,
        current=current,
        previous=previous,
        changes={
            "request_count": 0.2,
            "total_cost_microusd": 0.25,
            "p95_latency_ms": -0.08,
            "error_rate": -0.1,
            "feedback_score": 0.04,
        },
    )


def timeseries_record() -> TimeSeriesResponse:
    return TimeSeriesResponse(
        start=NOW - timedelta(days=7),
        end=NOW,
        bucket="1d",
        points=[
            TimeSeriesPoint(
                bucket=NOW - timedelta(days=offset),
                request_count=20 + offset,
                successful_requests=19 + offset,
                error_count=1,
                total_cost_microusd=1_500_000 + offset * 25_000,
                total_tokens=80_000 + offset * 1_000,
                p95_latency_ms=1_100 + offset * 20,
                feedback_score=0.8,
                feedback_sample_size=5,
                unpriced_requests=1 if offset == 0 else 0,
            )
            for offset in range(6, -1, -1)
        ],
    )


def breakdown_record(*, dimension: str = "model") -> BreakdownResponse:
    from traceledger.domain.analytics import BreakdownRow

    return BreakdownResponse(
        dimension=dimension,
        rows=[
            BreakdownRow(
                dimension=dimension,
                value="gpt-4.1-mini" if dimension == "model" else "openai",
                request_count=120,
                total_cost_microusd=12_500_000,
                total_tokens=605_000,
                error_rate=0.05,
                p95_latency_ms=1_240,
                feedback_score=0.84,
                feedback_sample_size=32,
            )
        ],
        metadata=ResultMetadata(limit=100, count=1, truncated=False),
    )


def request_record() -> RequestView:
    return RequestView(
        id=REQUEST_ID,
        event_id=EVENT_ID,
        project_id=PROJECT_ID,
        started_at=NOW - timedelta(minutes=3),
        ended_at=NOW - timedelta(minutes=3) + timedelta(milliseconds=820),
        provider="openai",
        model="gpt-4.1-mini",
        operation="chat",
        environment="production",
        feature="support_reply",
        team="support",
        status="success",
        error_type=None,
        input_tokens=420,
        output_tokens=110,
        cached_input_tokens=120,
        reasoning_tokens=0,
        total_tokens=530,
        latency_ms=820,
        time_to_first_token_ms=210,
        calculated_cost_microusd=10_500,
        provider_cost_microusd=None,
        effective_cost_microusd=10_500,
        pricing_status="priced",
        pricing_rate_id=UUID("88888888-8888-4888-8888-888888888888"),
        trace_id="trace-demo-1",
        span_id="span-demo-1",
        parent_span_id=None,
        session_hash="sha256:session",
        user_hash="sha256:user",
        prompt_hash="sha256:prompt",
        response_hash="sha256:response",
        tags={"team": "support"},
        quality_score=0.91,
        quality_sample_size=1,
        feedback_score=1.0,
        feedback_sample_size=1,
    )


class FakeDashboardClient:
    """In-memory implementation of the page-facing client protocol."""

    def __init__(self, projects: list[ProjectView] | None = None) -> None:
        self.projects = [project_record()] if projects is None else projects
        self.overview_response = overview_record()
        self.timeseries_response = timeseries_record()
        self.quality_points = [
            QualityCostPoint(
                request_id=REQUEST_ID,
                provider="openai",
                model="gpt-4.1-mini",
                feature="support_reply",
                effective_cost_microusd=10_500,
                quality_metric="task_success",
                quality_source="application",
                quality_score=0.91,
                quality_sample_size=1,
                feedback_score=1.0,
                feedback_sample_size=1,
            )
        ]
        self.quality_limit = 500
        self.quality_truncated = False
        self.requests = [request_record()]
        self.budgets = [
            BudgetView(
                id=UUID("99999999-9999-4999-8999-999999999999"),
                project_id=PROJECT_ID,
                name="Monthly LLM spend",
                period="monthly",
                limit_microusd=100_000_000,
                warning_percent=80,
                enabled=True,
                created_at=NOW,
                updated_at=NOW,
            )
        ]
        self.alerts = [
            AlertRuleView(
                id=RULE_ID,
                project_id=PROJECT_ID,
                name="Production cost guardrail",
                metric="total_cost_microusd",
                threshold=10_000_000,
                operator="above",
                window_minutes=60,
                minimum_samples=10,
                cooldown_minutes=60,
                baseline_multiplier=None,
                minimum_increase=None,
                channels=["email"],
                enabled=True,
                last_evaluated_at=NOW,
                created_at=NOW,
                updated_at=NOW,
            )
        ]
        self.alert_total = len(self.alerts)
        self.incidents = [
            IncidentView(
                id=INCIDENT_ID,
                rule_id=RULE_ID,
                project_id=PROJECT_ID,
                status="open",
                observed_value=12_500_000,
                threshold_value=10_000_000,
                sample_size=120,
                group_value="all",
                rationale="Spend threshold crossed",
                window_start=NOW - timedelta(hours=1),
                window_end=NOW,
                opened_at=NOW,
                acknowledged_at=None,
                recovered_at=None,
            )
        ]
        self.incident_total = len(self.incidents)
        self.deliveries = [
            DeliveryView(
                id=UUID("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"),
                incident_id=INCIDENT_ID,
                channel="email",
                attempt=1,
                status="delivered",
                response_classification="accepted",
                sanitized_error=None,
                attempted_at=NOW,
                delivered_at=NOW,
            )
        ]
        self.delivery_total = len(self.deliveries)
        self.keys = [
            APIKeyView(
                id=KEY_ID,
                project_id=PROJECT_ID,
                name="Production SDK",
                prefix="tlk_prod",
                scopes=["ingest"],
                created_at=NOW,
                last_used_at=NOW,
                revoked_at=None,
            )
        ]
        self.pricing = [
            PricingRateView(
                id=UUID("bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"),
                provider="openai",
                model="gpt-4.1-mini",
                effective_from=NOW - timedelta(days=30),
                effective_to=None,
                input_microusd_per_million=400_000,
                output_microusd_per_million=1_600_000,
                cached_input_microusd_per_million=100_000,
                reasoning_microusd_per_million=None,
                source="starter_catalog",
                source_version="2026-07-18",
                created_at=NOW,
            )
        ]
        self.list_error: DashboardApiError | None = None
        self.overview_calls: list[dict[str, QueryValue]] = []
        self.created_projects: list[dict[str, object]] = []
        self.created_alerts: list[dict[str, object]] = []
        self.tested_alerts: list[dict[str, object]] = []
        self.stale = False

    def clear_cache(self) -> None:
        pass

    def consume_stale_read(self) -> bool:
        stale = self.stale
        self.stale = False
        return stale

    def list_projects(self) -> list[ProjectView]:
        if self.list_error:
            raise self.list_error
        return self.projects

    def create_project(
        self, *, name: str, slug: str, description: str | None = None
    ) -> ProjectView:
        self.created_projects.append({"name": name, "slug": slug, "description": description})
        created = project_record().model_copy(
            update={"name": name, "slug": slug, "description": description}
        )
        self.projects.append(created)
        return created

    def dimensions(self, _params: Mapping[str, QueryValue]) -> DimensionsResponse:
        counts: dict[DimensionName, int] = {
            "providers": 1,
            "models": 1,
            "environments": 2,
            "features": 1,
            "statuses": 2,
        }
        return DimensionsResponse(
            providers=["openai"],
            models=["gpt-4.1-mini"],
            environments=["production", "staging"],
            features=["support_reply"],
            statuses=["success", "error"],
            metadata={
                name: ResultMetadata(limit=100, count=count, truncated=False)
                for name, count in counts.items()
            },
        )

    def overview(self, params: Mapping[str, QueryValue]) -> OverviewResponse:
        self.overview_calls.append(dict(params))
        return self.overview_response

    def timeseries(self, _params: Mapping[str, QueryValue]) -> TimeSeriesResponse:
        return self.timeseries_response

    def breakdown(self, _params: Mapping[str, QueryValue], *, dimension: str) -> BreakdownResponse:
        return breakdown_record(dimension=dimension)

    def model_comparison(self, _params: Mapping[str, QueryValue]) -> BreakdownResponse:
        return breakdown_record()

    def quality_cost(
        self,
        _params: Mapping[str, QueryValue],
        *,
        limit: int = 500,
    ) -> QualityCostResult:
        del limit
        return QualityCostResult(
            items=self.quality_points,
            limit=self.quality_limit,
            count=len(self.quality_points),
            truncated=self.quality_truncated,
        )

    def list_requests(
        self,
        _params: Mapping[str, QueryValue],
        *,
        page: int = 1,
        page_size: int = 50,
    ) -> RequestPage:
        return RequestPage(
            items=self.requests,
            total=len(self.requests),
            page=page,
            page_size=page_size,
            pages=1 if self.requests else 0,
        )

    def get_request(self, request_id: UUID) -> RequestView:
        return next(request for request in self.requests if request.id == request_id)

    def list_budgets(self, _project_id: UUID) -> list[BudgetView]:
        return self.budgets

    def create_budget(self, _project_id: UUID, **_payload: object) -> BudgetView:
        return self.budgets[0]

    def list_alerts(
        self,
        _project_id: UUID,
        *,
        page: int = 1,
        page_size: int = 50,
    ) -> AlertRulePage:
        start = (page - 1) * page_size
        items = self.alerts[start : start + page_size]
        return AlertRulePage(
            items=items,
            metadata=PageMetadata(
                total=self.alert_total,
                count=len(items),
                page=page,
                page_size=page_size,
                pages=(self.alert_total + page_size - 1) // page_size,
                truncated=self.alert_total > len(items),
            ),
        )

    def create_alert(self, _project_id: UUID, payload: Mapping[str, object]) -> AlertRuleView:
        self.created_alerts.append(dict(payload))
        return self.alerts[0]

    def test_alert_channels(self, payload: Mapping[str, object]) -> dict[str, dict[str, object]]:
        self.tested_alerts.append(dict(payload))
        return {"email": {"status": "sent", "classification": "accepted"}}

    def set_alert_enabled(
        self, _project_id: UUID, _rule_id: UUID, *, enabled: bool
    ) -> AlertRuleView:
        self.alerts[0] = self.alerts[0].model_copy(update={"enabled": enabled})
        return self.alerts[0]

    def list_incidents(
        self,
        _project_id: UUID,
        *,
        page: int = 1,
        page_size: int = 50,
    ) -> IncidentPage:
        start = (page - 1) * page_size
        items = self.incidents[start : start + page_size]
        return IncidentPage(
            items=items,
            metadata=PageMetadata(
                total=self.incident_total,
                count=len(items),
                page=page,
                page_size=page_size,
                pages=(self.incident_total + page_size - 1) // page_size,
                truncated=self.incident_total > len(items),
            ),
        )

    def acknowledge_incident(self, _project_id: UUID, _incident_id: UUID) -> IncidentView:
        self.incidents[0] = self.incidents[0].model_copy(update={"status": "acknowledged"})
        return self.incidents[0]

    def list_notification_deliveries(
        self,
        _project_id: UUID,
        *,
        page: int = 1,
        page_size: int = 100,
    ) -> DeliveryPage:
        start = (page - 1) * page_size
        items = self.deliveries[start : start + page_size]
        return DeliveryPage(
            items=items,
            metadata=PageMetadata(
                total=self.delivery_total,
                count=len(items),
                page=page,
                page_size=page_size,
                pages=(self.delivery_total + page_size - 1) // page_size,
                truncated=self.delivery_total > len(items),
            ),
        )

    def list_project_keys(self, _project_id: UUID) -> list[APIKeyView]:
        return self.keys

    def create_project_key(
        self, project_id: UUID, *, name: str, scopes: list[str]
    ) -> APIKeyCreated:
        return APIKeyCreated(
            **APIKeyView(
                id=UUID("cccccccc-cccc-4ccc-8ccc-cccccccccccc"),
                project_id=project_id,
                name=name,
                prefix="tlk_new",
                scopes=scopes,
                created_at=NOW,
                last_used_at=None,
                revoked_at=None,
            ).model_dump(),
            plaintext="tlk_new_secret_shown_once",
        )

    def revoke_project_key(self, _project_id: UUID, key_id: UUID) -> APIKeyView:
        key = next(item for item in self.keys if item.id == key_id)
        return key.model_copy(update={"revoked_at": NOW})

    def list_pricing(self) -> list[PricingRateView]:
        return self.pricing

    def sync_pricing(self) -> dict[str, int | str]:
        return {"status": "synced", "rates": 1}

    def health_ready(self) -> dict[str, str]:
        return {"status": "ready", "database": "reachable"}


@pytest.fixture
def fake_client() -> FakeDashboardClient:
    return FakeDashboardClient()


@pytest.fixture
def run_app() -> Callable[[FakeDashboardClient], AppTest]:
    app_path = Path(__file__).parents[2] / "src" / "traceledger" / "dashboard" / "app.py"

    def _run(client: FakeDashboardClient) -> AppTest:
        app = AppTest.from_file(str(app_path), default_timeout=8)
        app.session_state["_dashboard_client"] = client
        return app.run()

    return _run


__all__ = [
    "FakeDashboardClient",
    "fake_client",
    "overview_record",
    "project_record",
    "request_record",
    "run_app",
]
