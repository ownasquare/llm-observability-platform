from __future__ import annotations

from typing import Any

import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient
from prometheus_client import REGISTRY

from traceledger.api.app import create_app
from traceledger.api.middleware import UNMATCHED_ROUTE_LABEL
from traceledger.config import Settings
from traceledger.services.exports import RequestCsvExport


def _sample_value(name: str, labels: dict[str, str]) -> float:
    return REGISTRY.get_sample_value(name, labels) or 0.0


def _captured_app(
    monkeypatch: pytest.MonkeyPatch,
    log_events: list[tuple[str, dict[str, Any]]],
) -> FastAPI:
    class CaptureLogger:
        def info(self, event: str, **values: Any) -> None:
            log_events.append((event, values))

    def get_logger(_name: str) -> CaptureLogger:
        return CaptureLogger()

    monkeypatch.setattr("traceledger.api.middleware.structlog.get_logger", get_logger)
    return create_app(
        Settings(
            environment="test",
            demo_mode=False,
            database_url="sqlite:///:memory:",
            admin_token="contract-admin-token",
            _env_file=None,
        )
    )


def test_request_ids_and_metrics_are_exposed(api_client: TestClient) -> None:
    response = api_client.get("/health/live", headers={"X-Request-ID": "contract-request"})

    assert response.headers["X-Request-ID"] == "contract-request"
    metrics = api_client.get("/metrics")
    assert metrics.status_code == 200
    assert "traceledger_http_requests_total" in metrics.text


def test_oversized_body_is_rejected_and_observed_before_parsing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    log_events: list[tuple[str, dict[str, Any]]] = []
    application = _captured_app(monkeypatch, log_events)
    labels = {"method": "POST", "route": UNMATCHED_ROUTE_LABEL, "status": "413"}
    latency_labels = {"method": "POST", "route": UNMATCHED_ROUTE_LABEL}
    before_requests = _sample_value("traceledger_http_requests_total", labels)
    before_latency = _sample_value(
        "traceledger_http_request_duration_seconds_count", latency_labels
    )

    with TestClient(application) as client:
        response = client.post(
            "/api/v1/events",
            content=b"x" * 2_000_001,
            headers={
                "Content-Type": "application/json",
                "X-Request-ID": "contract-too-large",
            },
        )

    assert response.status_code == 413
    assert response.headers["X-Request-ID"] == "contract-too-large"
    assert response.json()["error"]["code"] == "body_too_large"
    assert _sample_value("traceledger_http_requests_total", labels) == before_requests + 1
    assert (
        _sample_value("traceledger_http_request_duration_seconds_count", latency_labels)
        == before_latency + 1
    )
    assert log_events[-1][0] == "http_request"
    assert log_events[-1][1]["route"] == UNMATCHED_ROUTE_LABEL
    assert log_events[-1][1]["status"] == 413


def test_chunked_body_limit_accepts_exact_bound_and_rejects_cumulative_overflow(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    log_events: list[tuple[str, dict[str, Any]]] = []
    application = _captured_app(monkeypatch, log_events)

    @application.post("/__tests__/body-size")
    async def body_size(request: Request) -> dict[str, int | str | None]:
        return {
            "length": len(await request.body()),
            "content_length": request.headers.get("content-length"),
        }

    def exact_chunks():  # type: ignore[no-untyped-def]
        yield b"x" * 1_000_000
        yield b"y" * 1_000_000

    def oversized_chunks():  # type: ignore[no-untyped-def]
        yield b"x" * 1_000_000
        yield b"y" * 1_000_001

    with TestClient(application) as client:
        exact = client.post(
            "/__tests__/body-size",
            content=exact_chunks(),
            headers={"Content-Type": "application/octet-stream"},
        )
        oversized = client.post(
            "/__tests__/body-size",
            content=oversized_chunks(),
            headers={"Content-Type": "application/octet-stream"},
        )

    assert exact.status_code == 200
    assert exact.json() == {"length": 2_000_000, "content_length": None}
    assert oversized.status_code == 413
    assert oversized.json()["error"]["code"] == "body_too_large"


@pytest.mark.parametrize("content_length", ["-1", "invalid", " 12", "+12", ""])
def test_malformed_content_length_fails_closed(
    content_length: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    log_events: list[tuple[str, dict[str, Any]]] = []
    application = _captured_app(monkeypatch, log_events)

    with TestClient(application) as client:
        response = client.get("/health/live", headers={"Content-Length": content_length})

    assert response.status_code == 400
    assert response.json()["error"]["code"] == "invalid_content_length"


def test_extremely_large_declared_content_length_is_rejected_without_integer_parsing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    log_events: list[tuple[str, dict[str, Any]]] = []
    application = _captured_app(monkeypatch, log_events)

    with TestClient(application) as client:
        response = client.get("/health/live", headers={"Content-Length": "9" * 5_000})

    assert response.status_code == 413
    assert response.json()["error"]["code"] == "body_too_large"


def test_distinct_unknown_urls_share_the_unmatched_route_label(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    log_events: list[tuple[str, dict[str, Any]]] = []
    application = _captured_app(monkeypatch, log_events)
    labels = {"method": "GET", "route": UNMATCHED_ROUTE_LABEL, "status": "404"}
    before_requests = _sample_value("traceledger_http_requests_total", labels)

    with TestClient(application) as client:
        first = client.get("/unknown/customer-123")
        second = client.get("/unknown/customer-456")

    assert first.status_code == second.status_code == 404
    assert first.json()["error"]["code"] == "not_found"
    assert first.json()["error"]["message"] == "resource not found"
    assert first.json()["error"]["request_id"] == first.headers["X-Request-ID"]
    assert _sample_value("traceledger_http_requests_total", labels) == before_requests + 2
    unmatched_logs = [values for _, values in log_events if values["status"] == 404]
    assert [values["route"] for values in unmatched_logs] == [
        UNMATCHED_ROUTE_LABEL,
        UNMATCHED_ROUTE_LABEL,
    ]
    assert "customer-123" not in str(log_events)
    assert "customer-456" not in str(log_events)


def test_method_not_allowed_uses_the_stable_envelope_and_preserves_allow(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    log_events: list[tuple[str, dict[str, Any]]] = []
    application = _captured_app(monkeypatch, log_events)

    with TestClient(application) as client:
        response = client.post(
            "/health/live", headers={"X-Request-ID": "contract-method-not-allowed"}
        )

    assert response.status_code == 405
    assert response.headers["X-Request-ID"] == "contract-method-not-allowed"
    assert "GET" in response.headers["Allow"]
    assert response.json() == {
        "error": {
            "code": "method_not_allowed",
            "message": "method not allowed",
            "request_id": "contract-method-not-allowed",
        }
    }


def test_unexpected_exceptions_keep_the_stable_envelope_metrics_and_safe_log(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    log_events: list[tuple[str, dict[str, Any]]] = []
    application = _captured_app(monkeypatch, log_events)
    secret_detail = "provider credential must not escape"

    @application.get("/__tests__/unexpected")
    def unexpected() -> None:
        raise RuntimeError(secret_detail)

    labels = {"method": "GET", "route": "/__tests__/unexpected", "status": "500"}
    before_requests = _sample_value("traceledger_http_requests_total", labels)
    latency_labels = {"method": "GET", "route": "/__tests__/unexpected"}
    before_latency = _sample_value(
        "traceledger_http_request_duration_seconds_count", latency_labels
    )

    with TestClient(application, raise_server_exceptions=False) as client:
        response = client.get(
            "/__tests__/unexpected", headers={"X-Request-ID": "contract-unexpected"}
        )

    assert response.status_code == 500
    assert response.headers["X-Request-ID"] == "contract-unexpected"
    assert response.json() == {
        "error": {
            "code": "internal_error",
            "message": "internal server error",
            "request_id": "contract-unexpected",
        }
    }
    assert secret_detail not in response.text
    assert _sample_value("traceledger_http_requests_total", labels) == before_requests + 1
    assert (
        _sample_value("traceledger_http_request_duration_seconds_count", latency_labels)
        == before_latency + 1
    )
    assert log_events[-1][0] == "http_request"
    assert log_events[-1][1]["request_id"] == "contract-unexpected"
    assert log_events[-1][1]["method"] == "GET"
    assert log_events[-1][1]["route"] == "/__tests__/unexpected"
    assert log_events[-1][1]["status"] == 500
    assert secret_detail not in str(log_events)


def test_csv_export_discloses_applied_limit_count_and_truncation(
    api_client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def limited_export(*_args: object, limit: int) -> RequestCsvExport:
        return RequestCsvExport(
            content="request_id\nrequest-1\n",
            limit=limit,
            result_count=1,
            truncated=True,
        )

    monkeypatch.setattr("traceledger.api.routes.exports.requests_csv", limited_export)
    response = api_client.get("/api/v1/exports/requests.csv")

    assert response.status_code == 200
    assert response.headers["X-TraceLedger-Result-Limit"] == "10000"
    assert response.headers["X-TraceLedger-Result-Count"] == "1"
    assert response.headers["X-TraceLedger-Result-Truncated"] == "true"
