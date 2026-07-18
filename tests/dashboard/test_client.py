"""Network-free contract tests for the dashboard API client."""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import UUID

import httpx
import pytest

from traceledger.dashboard.client import DashboardApiClient, DashboardApiError

ADMIN_TOKEN = "admin_test_do_not_display_this_secret"
PROJECT_ID = UUID("11111111-1111-4111-8111-111111111111")


def _project_payload(*, name: str = "Customer support") -> dict[str, object]:
    return {
        "id": str(PROJECT_ID),
        "workspace_id": "22222222-2222-4222-8222-222222222222",
        "name": name,
        "slug": "customer-support",
        "description": "Production support workflows",
        "created_at": "2026-07-18T12:00:00Z",
        "archived_at": None,
    }


def _metrics(*, requests: int = 3, unpriced: int = 1) -> dict[str, object]:
    return {
        "request_count": requests,
        "successful_requests": max(0, requests - 1),
        "error_count": 1 if requests else 0,
        "total_cost_microusd": 125_000,
        "average_cost_microusd": 41_667 if requests else None,
        "input_tokens": 1_200,
        "output_tokens": 400,
        "p50_latency_ms": 320,
        "p95_latency_ms": 880,
        "p99_latency_ms": 910,
        "error_rate": 1 / requests if requests else None,
        "feedback_score": 0.8,
        "feedback_sample_size": 2,
        "unpriced_requests": unpriced,
        "unpriced_tokens": 100 if unpriced else 0,
    }


def _overview_payload() -> dict[str, object]:
    return {
        "generated_at": "2026-07-18T12:00:00Z",
        "start": "2026-07-11T12:00:00Z",
        "end": "2026-07-18T12:00:00Z",
        "current": _metrics(),
        "previous": _metrics(requests=2, unpriced=0),
        "changes": {
            "request_count": 0.5,
            "total_cost_microusd": 0.25,
            "p95_latency_ms": -0.1,
            "error_rate": -0.2,
            "feedback_score": 0.05,
        },
    }


def _quality_cost_payload() -> list[dict[str, object]]:
    return [
        {
            "request_id": "33333333-3333-4333-8333-333333333333",
            "provider": "openai",
            "model": "gpt-4.1-mini",
            "feature": "support_reply",
            "effective_cost_microusd": 10_500,
            "quality_metric": "task_success",
            "quality_source": "application",
            "quality_score": 0.91,
            "quality_sample_size": 1,
            "feedback_score": 1.0,
            "feedback_sample_size": 1,
        }
    ]


def test_client_sends_admin_token_and_parses_typed_overview() -> None:
    captured: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["path"] = request.url.path
        captured["params"] = dict(request.url.params)
        captured["token"] = request.headers.get("x-admin-token")
        return httpx.Response(200, json=_overview_payload())

    client = DashboardApiClient(
        "http://127.0.0.1:8011",
        admin_token=ADMIN_TOKEN,
        transport=httpx.MockTransport(handler),
    )
    overview = client.overview(
        {
            "project_id": str(PROJECT_ID),
            "environment": "production",
            "start": "2026-07-11T12:00:00Z",
            "end": "2026-07-18T12:00:00Z",
            "bucket": "1d",
        }
    )

    assert captured["path"] == "/api/v1/overview"
    assert captured["token"] == ADMIN_TOKEN
    assert captured["params"] == {
        "project_id": str(PROJECT_ID),
        "environment": "production",
        "start": "2026-07-11T12:00:00Z",
        "end": "2026-07-18T12:00:00Z",
        "bucket": "1d",
    }
    assert overview.current.request_count == 3
    assert overview.current.unpriced_requests == 1
    assert ADMIN_TOKEN not in repr(client)


def test_fresh_reads_are_cached_by_path_and_filter_set() -> None:
    calls = 0

    def handler(_request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(200, json=_overview_payload())

    client = DashboardApiClient(
        "http://testserver",
        cache_seconds=15,
        clock=lambda: 10.0,
        transport=httpx.MockTransport(handler),
    )

    first = client.overview({"project_id": str(PROJECT_ID)})
    second = client.overview({"project_id": str(PROJECT_ID)})

    assert calls == 1
    assert first is second
    assert client.consume_stale_read() is False


def test_expired_read_falls_back_to_stale_data_when_api_is_unavailable() -> None:
    now = [0.0]
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        if calls == 1:
            return httpx.Response(200, json=_overview_payload())
        raise httpx.ConnectError("offline", request=request)

    client = DashboardApiClient(
        "http://testserver",
        cache_seconds=15,
        max_read_retries=0,
        clock=lambda: now[0],
        transport=httpx.MockTransport(handler),
    )
    first = client.overview({"project_id": str(PROJECT_ID)})
    now[0] = 20.0
    stale = client.overview({"project_id": str(PROJECT_ID)})

    assert stale is first
    assert calls == 2
    assert client.consume_stale_read() is True
    assert client.consume_stale_read() is False


def test_mutation_is_not_cached_and_invalidates_prior_reads() -> None:
    project_reads = 0
    creates = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal creates, project_reads
        if request.method == "POST":
            creates += 1
            return httpx.Response(201, json=_project_payload(name="New project"))
        project_reads += 1
        return httpx.Response(200, json=[_project_payload()])

    client = DashboardApiClient("http://testserver", transport=httpx.MockTransport(handler))
    client.list_projects()
    client.list_projects()
    created = client.create_project(name="New project", slug="new-project")
    client.list_projects()

    assert created.name == "New project"
    assert creates == 1
    assert project_reads == 2


def test_nested_api_errors_are_sanitized_for_display() -> None:
    exposed = "tlk_dashboard_must_not_echo_this_secret"
    client = DashboardApiClient(
        "http://testserver",
        admin_token=ADMIN_TOKEN,
        max_read_retries=0,
        transport=httpx.MockTransport(
            lambda _request: httpx.Response(
                401,
                json={
                    "error": {
                        "code": "unauthorized",
                        "message": f"X-Admin-Token: {exposed} was rejected",
                        "request_id": "request-denied",
                    }
                },
            )
        ),
    )

    with pytest.raises(DashboardApiError) as raised:
        client.list_projects()

    assert raised.value.code == "unauthorized"
    assert raised.value.status_code == 401
    assert raised.value.request_id == "request-denied"
    assert exposed not in raised.value.message
    assert "[redacted]" in raised.value.message


def test_invalid_response_shape_is_a_typed_error() -> None:
    client = DashboardApiClient(
        "http://testserver",
        transport=httpx.MockTransport(lambda _request: httpx.Response(200, json={"items": []})),
    )

    with pytest.raises(DashboardApiError, match="unexpected format") as raised:
        client.list_projects()

    assert raised.value.code == "invalid_response"


def test_explicit_timeouts_are_finite() -> None:
    client = DashboardApiClient(
        "http://testserver",
        transport=httpx.MockTransport(lambda _request: httpx.Response(200, json={})),
    )
    assert client.timeout.connect == 3.0
    assert client.timeout.read == 12.0
    assert client.timeout.write == 12.0
    assert client.timeout.pool == 3.0


def test_health_read_is_never_cached() -> None:
    calls = 0

    def handler(_request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(
            200,
            json={"status": "ready", "database": "reachable", "at": datetime.now(UTC).isoformat()},
        )

    client = DashboardApiClient("http://testserver", transport=httpx.MockTransport(handler))
    client.health_ready()
    client.health_ready()
    assert calls == 2


def test_project_list_returns_uuid_identifiers() -> None:
    client = DashboardApiClient(
        "http://testserver",
        transport=httpx.MockTransport(
            lambda _request: httpx.Response(200, json=[_project_payload()])
        ),
    )
    assert client.list_projects()[0].id == PROJECT_ID


def test_quality_cost_propagates_bounded_result_headers_and_cache() -> None:
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        assert request.url.params["limit"] == "25"
        return httpx.Response(
            200,
            json=_quality_cost_payload(),
            headers={
                "X-TraceLedger-Result-Limit": "25",
                "X-TraceLedger-Result-Count": "1",
                "X-TraceLedger-Result-Truncated": "true",
            },
        )

    client = DashboardApiClient(
        "http://testserver",
        cache_seconds=15,
        clock=lambda: 10.0,
        transport=httpx.MockTransport(handler),
    )
    first = client.quality_cost({"project_id": str(PROJECT_ID)}, limit=25)
    second = client.quality_cost({"project_id": str(PROJECT_ID)}, limit=25)

    assert calls == 1
    assert first is second
    assert first.limit == 25
    assert first.count == 1
    assert first.truncated is True
    assert first.items[0].quality_metric == "task_success"
    assert first.items[0].quality_source == "application"
    assert first.items[0].quality_score == 0.91


@pytest.mark.parametrize(
    "headers",
    [
        {},
        {
            "X-TraceLedger-Result-Limit": "not-an-integer",
            "X-TraceLedger-Result-Count": "1",
            "X-TraceLedger-Result-Truncated": "true",
        },
        {
            "X-TraceLedger-Result-Limit": "25",
            "X-TraceLedger-Result-Count": "2",
            "X-TraceLedger-Result-Truncated": "sometimes",
        },
    ],
)
def test_quality_cost_rejects_missing_or_inconsistent_bound_headers(
    headers: dict[str, str],
) -> None:
    client = DashboardApiClient(
        "http://testserver",
        transport=httpx.MockTransport(
            lambda _request: httpx.Response(200, json=_quality_cost_payload(), headers=headers)
        ),
    )

    with pytest.raises(DashboardApiError) as raised:
        client.quality_cost({"project_id": str(PROJECT_ID)})

    assert raised.value.code == "invalid_response"


def test_alert_clients_parse_bounded_page_metadata() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.params["page"] == "2"
        assert request.url.params["page_size"] == "1"
        metadata = {
            "total": 3,
            "count": 1,
            "page": 2,
            "page_size": 1,
            "pages": 3,
            "truncated": True,
        }
        if request.url.path == "/api/v1/alerts":
            item = {
                "id": "55555555-5555-4555-8555-555555555555",
                "project_id": str(PROJECT_ID),
                "name": "Cost guardrail",
                "metric": "total_cost_microusd",
                "threshold": 1_000_000,
                "operator": "above",
                "window_minutes": 60,
                "minimum_samples": 10,
                "cooldown_minutes": 60,
                "baseline_multiplier": None,
                "minimum_increase": None,
                "channels": ["email"],
                "enabled": True,
                "last_evaluated_at": None,
                "created_at": "2026-07-18T12:00:00Z",
                "updated_at": "2026-07-18T12:00:00Z",
            }
        elif request.url.path == "/api/v1/incidents":
            item = {
                "id": "66666666-6666-4666-8666-666666666666",
                "rule_id": "55555555-5555-4555-8555-555555555555",
                "project_id": str(PROJECT_ID),
                "status": "open",
                "observed_value": 2_000_000,
                "threshold_value": 1_000_000,
                "sample_size": 20,
                "group_value": "all",
                "rationale": "triggered",
                "window_start": "2026-07-18T11:00:00Z",
                "window_end": "2026-07-18T12:00:00Z",
                "opened_at": "2026-07-18T12:00:00Z",
                "acknowledged_at": None,
                "recovered_at": None,
            }
        else:
            assert request.url.path == "/api/v1/notification-deliveries"
            item = {
                "id": "77777777-7777-4777-8777-777777777777",
                "incident_id": "66666666-6666-4666-8666-666666666666",
                "channel": "email",
                "attempt": 1,
                "status": "delivered",
                "response_classification": "accepted",
                "sanitized_error": None,
                "attempted_at": "2026-07-18T12:00:00Z",
                "delivered_at": "2026-07-18T12:00:00Z",
            }
        return httpx.Response(200, json={"items": [item], "metadata": metadata})

    client = DashboardApiClient(
        "http://testserver",
        transport=httpx.MockTransport(handler),
    )

    alerts = client.list_alerts(PROJECT_ID, page=2, page_size=1)
    incidents = client.list_incidents(PROJECT_ID, page=2, page_size=1)
    deliveries = client.list_notification_deliveries(PROJECT_ID, page=2, page_size=1)

    assert alerts.metadata.total == 3
    assert incidents.metadata.truncated is True
    assert deliveries.metadata.count == 1
