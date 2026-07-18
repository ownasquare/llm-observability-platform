from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from traceledger.services.projects import DEMO_INGEST_KEY


def event_payload(*, event_id=None, model: str = "gpt-4.1-mini") -> dict[str, object]:  # type: ignore[no-untyped-def]
    started = datetime.now(UTC) - timedelta(minutes=5)
    return {
        "schema_version": "1.0",
        "event_id": str(event_id or uuid4()),
        "started_at": started.isoformat(),
        "ended_at": (started + timedelta(milliseconds=640)).isoformat(),
        "provider": "openai",
        "model": model,
        "operation": "support-answer",
        "environment": "production",
        "feature": "copilot",
        "status": "success",
        "usage": {
            "input_tokens": 1000,
            "output_tokens": 250,
            "cached_input_tokens": 100,
        },
        "quality_signals": [{"name": "task_success", "value": 0.9}],
        "tags": {"region": "us-west"},
    }


def ingest_headers() -> dict[str, str]:
    return {"Authorization": f"Bearer {DEMO_INGEST_KEY}"}


def test_health_projects_and_openapi_contract(api_client: TestClient) -> None:
    assert api_client.get("/health/live").json()["status"] == "ok"
    assert api_client.get("/health/ready").json()["status"] == "ready"
    projects = api_client.get("/api/v1/projects").json()
    assert projects[0]["slug"] == "customer-support"

    operations = {
        operation["operationId"]
        for path in api_client.get("/openapi.json").json()["paths"].values()
        for operation in path.values()
    }
    assert {
        "ingest_event",
        "ingest_event_batch",
        "get_overview",
        "get_timeseries",
        "list_requests",
        "create_alert_rule",
    } <= operations


def test_ingest_replay_feedback_and_analytics_flow(api_client: TestClient) -> None:
    event_id = uuid4()
    payload = event_payload(event_id=event_id)
    first = api_client.post("/api/v1/events", headers=ingest_headers(), json=payload)
    replay = api_client.post("/api/v1/events", headers=ingest_headers(), json=payload)

    assert first.status_code == 200
    assert first.json()["status"] == "accepted"
    assert first.json()["pricing_status"] == "priced"
    assert replay.json()["status"] == "duplicate"

    feedback = api_client.post(
        "/api/v1/feedback",
        headers=ingest_headers(),
        json={"event_id": str(event_id), "score": 1.0, "comment": "Resolved my issue"},
    )
    assert feedback.status_code == 200

    project_id = api_client.get("/api/v1/projects").json()[0]["id"]
    overview = api_client.get("/api/v1/overview", params={"project_id": project_id}).json()
    assert overview["current"]["request_count"] == 1
    assert overview["current"]["total_cost_microusd"] > 0
    assert overview["current"]["feedback_score"] == 1.0

    requests = api_client.get("/api/v1/requests", params={"project_id": project_id}).json()
    assert requests["total"] == 1
    assert requests["items"][0]["quality_score"] == 0.9
    assert requests["items"][0]["feedback_score"] == 1.0


def test_unknown_pricing_and_batch_rejection_are_explicit(api_client: TestClient) -> None:
    valid = event_payload(model="future-unpriced-model")
    stale = event_payload()
    stale_started = datetime.now(UTC) - timedelta(days=100)
    stale["started_at"] = stale_started.isoformat()
    stale["ended_at"] = (stale_started + timedelta(milliseconds=640)).isoformat()

    response = api_client.post(
        "/api/v1/events/batch",
        headers=ingest_headers(),
        json={"events": [valid, stale]},
    )

    assert response.status_code == 200
    assert response.json()["accepted"] == 1
    assert response.json()["rejected"] == 1
    assert response.json()["receipts"][0]["pricing_status"] == "unpriced"
    assert response.json()["receipts"][1]["error_code"] == "backfill_too_old"


def test_auth_and_privacy_fail_closed(api_client: TestClient) -> None:
    missing = api_client.post("/api/v1/events", json=event_payload())
    assert missing.status_code == 401
    assert missing.json()["error"]["code"] == "unauthorized"

    with_content = event_payload()
    with_content["prompt"] = "must never be captured"
    rejected = api_client.post(
        "/api/v1/events",
        headers=ingest_headers(),
        json=with_content,
    )
    assert rejected.status_code == 422
    assert rejected.json()["error"]["code"] == "validation_error"


def test_nested_and_mutation_payloads_reject_undeclared_fields(api_client: TestClient) -> None:
    nested_usage = event_payload()
    usage = nested_usage["usage"]
    assert isinstance(usage, dict)
    usage["input_token"] = 9_999

    nested_quality = event_payload()
    quality_signals = nested_quality["quality_signals"]
    assert isinstance(quality_signals, list)
    assert isinstance(quality_signals[0], dict)
    quality_signals[0]["raw_response"] = "must not be accepted"

    batch_event = event_payload()
    feedback_event = event_payload()
    responses = [
        api_client.post("/api/v1/events", headers=ingest_headers(), json=nested_usage),
        api_client.post("/api/v1/events", headers=ingest_headers(), json=nested_quality),
        api_client.post(
            "/api/v1/events/batch",
            headers=ingest_headers(),
            json={"events": [batch_event], "raw_events": ["must not be accepted"]},
        ),
        api_client.post(
            "/api/v1/feedback",
            headers=ingest_headers(),
            json={
                "event_id": feedback_event["event_id"],
                "score": 1.0,
                "raw_comment": "must not be accepted",
            },
        ),
    ]

    assert all(response.status_code == 422 for response in responses)
    assert all(response.json()["error"]["code"] == "validation_error" for response in responses)
    assert all("must not be accepted" not in response.text for response in responses)


def test_project_key_budget_and_alert_management(api_client: TestClient) -> None:
    project_id = api_client.get("/api/v1/projects").json()[0]["id"]
    created_key = api_client.post(
        f"/api/v1/projects/{project_id}/keys",
        json={"name": "Production telemetry", "scopes": ["ingest"]},
    ).json()
    listed_keys = api_client.get(f"/api/v1/projects/{project_id}/keys").json()
    assert created_key["plaintext"].startswith("tlk_")
    assert all("plaintext" not in item for item in listed_keys)

    budget = api_client.post(
        "/api/v1/budgets",
        params={"project_id": project_id},
        json={"name": "Monthly production", "limit_microusd": 100_000_000},
    )
    assert budget.status_code == 201

    rule = api_client.post(
        "/api/v1/alerts",
        params={"project_id": project_id},
        json={
            "name": "Error rate",
            "metric": "error_rate",
            "threshold": 0.05,
            "minimum_samples": 10,
            "channels": ["email"],
        },
    )
    assert rule.status_code == 201
    listed = api_client.get("/api/v1/alerts", params={"project_id": project_id}).json()
    assert listed["items"][0]["metric"] == "error_rate"
    assert listed["metadata"]["count"] == len(listed["items"])


@pytest.mark.parametrize(
    "invalid_field",
    [
        {"threshold_typo": 0.05},
        {"channels": ["email", "email"]},
        {"minimum_samples": 2_147_483_648},
        {"threshold": "NaN"},
    ],
)
def test_alert_api_rejects_invalid_public_rule_contract(
    api_client: TestClient,
    invalid_field: dict[str, object],
) -> None:
    project_id = api_client.get("/api/v1/projects").json()[0]["id"]
    payload: dict[str, object] = {
        "name": "Invalid alert",
        "metric": "error_rate",
        "threshold": 0.05,
    }
    payload.update(invalid_field)

    response = api_client.post(
        "/api/v1/alerts",
        params={"project_id": project_id},
        json=payload,
    )

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "validation_error"


def test_alert_read_routes_are_paginated_and_page_size_capped(api_client: TestClient) -> None:
    project_id = api_client.get("/api/v1/projects").json()[0]["id"]
    routes = ["/api/v1/alerts", "/api/v1/incidents", "/api/v1/notification-deliveries"]

    for route in routes:
        response = api_client.get(
            route,
            params={"project_id": project_id, "page": 1, "page_size": 1},
        )
        assert response.status_code == 200
        payload = response.json()
        assert set(payload) == {"items", "metadata"}
        assert payload["metadata"]["page"] == 1
        assert payload["metadata"]["page_size"] == 1
        assert payload["metadata"]["count"] == len(payload["items"])

        oversized = api_client.get(
            route,
            params={"project_id": project_id, "page_size": 201},
        )
        assert oversized.status_code == 422
