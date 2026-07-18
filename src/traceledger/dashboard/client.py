"""Typed, cache-aware HTTP client for the Streamlit operations console."""

from __future__ import annotations

import re
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal, TypeVar, cast
from urllib.parse import urlsplit
from uuid import UUID

import httpx
from pydantic import AwareDatetime, BaseModel, Field, TypeAdapter, ValidationError, model_validator

from traceledger.domain.alerts import (
    AlertRulePage,
    AlertRuleView,
    DeliveryPage,
    IncidentPage,
    IncidentView,
)
from traceledger.domain.analytics import (
    BreakdownResponse,
    DimensionsResponse,
    OverviewResponse,
    RequestPage,
    RequestView,
    TimeSeriesResponse,
)
from traceledger.domain.projects import APIKeyCreated, APIKeyView, BudgetView, ProjectView

DEFAULT_TIMEOUT = httpx.Timeout(connect=3.0, read=12.0, write=12.0, pool=3.0)
QueryValue = str | int | float | bool
ModelT = TypeVar("ModelT")
_MAX_ERROR_LENGTH = 260
_SENSITIVE_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"(?i)\b(?:x-admin-token|authorization|api[_-]?key)\s*[:=]\s*\S+"),
    re.compile(r"\btlk_[A-Za-z0-9_-]{8,}\b"),
    re.compile(r"\bsk-[A-Za-z0-9_-]{8,}\b"),
    re.compile(r"(?i)\b(?:token|secret|password)=([^\s&]+)"),
)


def _sanitize(value: object, *, fallback: str) -> str:
    if not isinstance(value, str):
        return fallback
    message = " ".join(value.replace("\x00", "").split())
    for pattern in _SENSITIVE_PATTERNS:
        message = pattern.sub("[redacted]", message)
    if not message:
        return fallback
    if len(message) > _MAX_ERROR_LENGTH:
        return f"{message[: _MAX_ERROR_LENGTH - 1]}…"
    return message


class DashboardApiError(RuntimeError):
    """A secret-safe API failure suitable for display in the dashboard."""

    def __init__(
        self,
        message: str,
        *,
        code: str = "api_error",
        status_code: int | None = None,
        request_id: str | None = None,
        retryable: bool = False,
    ) -> None:
        safe_message = _sanitize(message, fallback="The API request could not be completed.")
        super().__init__(safe_message)
        self.message = safe_message
        self.code = code
        self.status_code = status_code
        self.request_id = request_id
        self.retryable = retryable


class PricingRateView(BaseModel):
    id: UUID
    provider: str
    model: str
    effective_from: AwareDatetime
    effective_to: AwareDatetime | None
    input_microusd_per_million: int
    output_microusd_per_million: int
    cached_input_microusd_per_million: int | None
    reasoning_microusd_per_million: int | None
    source: str
    source_version: str
    created_at: datetime


class QualityCostPoint(BaseModel):
    request_id: UUID
    provider: str
    model: str
    feature: str | None
    effective_cost_microusd: int | None
    quality_metric: Literal["task_success"]
    quality_source: Literal["application"]
    quality_score: float | None
    quality_sample_size: int
    feedback_score: float | None
    feedback_sample_size: int


class QualityCostResult(BaseModel):
    """A bounded quality/cost scatter result with response provenance."""

    items: list[QualityCostPoint]
    limit: int = Field(ge=1, le=1_000)
    count: int = Field(ge=0)
    truncated: bool

    @model_validator(mode="after")
    def validate_count(self) -> QualityCostResult:
        if self.count != len(self.items):
            raise ValueError("count must match returned quality/cost items")
        if self.count > self.limit:
            raise ValueError("count cannot exceed limit")
        return self


@dataclass(frozen=True, slots=True)
class _CacheEntry:
    value: object
    fetched_at: float


class DashboardApiClient:
    """Admin-only API client with short read caching and stale-data fallback."""

    def __init__(
        self,
        base_url: str,
        *,
        admin_token: str | None = None,
        cache_seconds: float = 15.0,
        max_read_retries: int = 1,
        timeout: httpx.Timeout = DEFAULT_TIMEOUT,
        transport: httpx.BaseTransport | None = None,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        clean_url = base_url.strip().rstrip("/")
        parsed = urlsplit(clean_url)
        if parsed.scheme not in {"http", "https"} or not parsed.hostname:
            raise ValueError("base_url must be an absolute HTTP or HTTPS URL.")
        if parsed.username or parsed.password or parsed.query or parsed.fragment:
            raise ValueError("base_url cannot contain credentials, a query, or a fragment.")
        if cache_seconds < 0 or cache_seconds > 300:
            raise ValueError("cache_seconds must be between 0 and 300.")
        if max_read_retries < 0 or max_read_retries > 2:
            raise ValueError("max_read_retries must be between 0 and 2.")
        headers = {"Accept": "application/json"}
        if admin_token:
            headers["X-Admin-Token"] = admin_token
        self._base_url = clean_url
        self._client = httpx.Client(
            base_url=clean_url,
            headers=headers,
            timeout=timeout,
            transport=transport,
            follow_redirects=False,
        )
        self.cache_seconds = cache_seconds
        self.max_read_retries = max_read_retries
        self._clock = clock
        self._sleep = sleep
        self._cache: dict[str, _CacheEntry] = {}
        self._stale_read = False
        self._closed = False

    def __repr__(self) -> str:
        return f"DashboardApiClient(base_url={self._base_url!r})"

    @property
    def timeout(self) -> httpx.Timeout:
        return self._client.timeout

    def close(self) -> None:
        if not self._closed:
            self._client.close()
            self._closed = True

    def __enter__(self) -> DashboardApiClient:
        return self

    def __exit__(self, *_args: object) -> None:
        self.close()

    def clear_cache(self) -> None:
        self._cache.clear()
        self._stale_read = False

    def consume_stale_read(self) -> bool:
        stale = self._stale_read
        self._stale_read = False
        return stale

    def health_ready(self) -> dict[str, str]:
        payload = self._get("/health/ready", dict[str, str], cache=False)
        return cast(dict[str, str], payload)

    def list_projects(self) -> list[ProjectView]:
        return cast(list[ProjectView], self._get("/api/v1/projects", list[ProjectView]))

    def create_project(
        self, *, name: str, slug: str, description: str | None = None
    ) -> ProjectView:
        body: dict[str, object] = {"name": name, "slug": slug}
        if description:
            body["description"] = description
        return cast(
            ProjectView,
            self._mutate("POST", "/api/v1/projects", body=body, model=ProjectView),
        )

    def list_project_keys(self, project_id: UUID) -> list[APIKeyView]:
        return cast(
            list[APIKeyView],
            self._get(f"/api/v1/projects/{project_id}/keys", list[APIKeyView]),
        )

    def create_project_key(
        self, project_id: UUID, *, name: str, scopes: list[str]
    ) -> APIKeyCreated:
        return cast(
            APIKeyCreated,
            self._mutate(
                "POST",
                f"/api/v1/projects/{project_id}/keys",
                body={"name": name, "scopes": scopes},
                model=APIKeyCreated,
            ),
        )

    def revoke_project_key(self, project_id: UUID, key_id: UUID) -> APIKeyView:
        return cast(
            APIKeyView,
            self._mutate(
                "POST",
                f"/api/v1/projects/{project_id}/keys/{key_id}/revoke",
                model=APIKeyView,
            ),
        )

    def overview(self, params: Mapping[str, QueryValue]) -> OverviewResponse:
        return cast(
            OverviewResponse,
            self._get("/api/v1/overview", OverviewResponse, params=params),
        )

    def timeseries(self, params: Mapping[str, QueryValue]) -> TimeSeriesResponse:
        return cast(
            TimeSeriesResponse,
            self._get("/api/v1/analytics/timeseries", TimeSeriesResponse, params=params),
        )

    def breakdown(self, params: Mapping[str, QueryValue], *, dimension: str) -> BreakdownResponse:
        query = dict(params)
        query["dimension"] = dimension
        return cast(
            BreakdownResponse,
            self._get("/api/v1/analytics/breakdowns", BreakdownResponse, params=query),
        )

    def model_comparison(self, params: Mapping[str, QueryValue]) -> BreakdownResponse:
        return cast(
            BreakdownResponse,
            self._get("/api/v1/analytics/model-comparison", BreakdownResponse, params=params),
        )

    def quality_cost(
        self,
        params: Mapping[str, QueryValue],
        *,
        limit: int = 500,
    ) -> QualityCostResult:
        if limit < 1 or limit > 1_000:
            raise ValueError("limit must be between 1 and 1000")
        query = dict(params)
        query["limit"] = limit
        return self._get_quality_cost(query)

    def list_requests(
        self,
        params: Mapping[str, QueryValue],
        *,
        page: int = 1,
        page_size: int = 50,
    ) -> RequestPage:
        query = dict(params)
        query.update({"page": page, "page_size": page_size})
        return cast(RequestPage, self._get("/api/v1/requests", RequestPage, params=query))

    def get_request(self, request_id: UUID) -> RequestView:
        return cast(RequestView, self._get(f"/api/v1/requests/{request_id}", RequestView))

    def dimensions(self, params: Mapping[str, QueryValue]) -> DimensionsResponse:
        return cast(
            DimensionsResponse,
            self._get("/api/v1/dimensions", DimensionsResponse, params=params),
        )

    def list_budgets(self, project_id: UUID) -> list[BudgetView]:
        return cast(
            list[BudgetView],
            self._get("/api/v1/budgets", list[BudgetView], params={"project_id": str(project_id)}),
        )

    def create_budget(
        self,
        project_id: UUID,
        *,
        name: str,
        period: str,
        limit_microusd: int,
        warning_percent: int,
    ) -> BudgetView:
        return cast(
            BudgetView,
            self._mutate(
                "POST",
                "/api/v1/budgets",
                params={"project_id": str(project_id)},
                body={
                    "name": name,
                    "period": period,
                    "limit_microusd": limit_microusd,
                    "warning_percent": warning_percent,
                    "enabled": True,
                },
                model=BudgetView,
            ),
        )

    def list_alerts(
        self,
        project_id: UUID,
        *,
        page: int = 1,
        page_size: int = 50,
    ) -> AlertRulePage:
        return cast(
            AlertRulePage,
            self._get(
                "/api/v1/alerts",
                AlertRulePage,
                params={"project_id": str(project_id), "page": page, "page_size": page_size},
            ),
        )

    def create_alert(self, project_id: UUID, payload: Mapping[str, object]) -> AlertRuleView:
        return cast(
            AlertRuleView,
            self._mutate(
                "POST",
                "/api/v1/alerts",
                params={"project_id": str(project_id)},
                body=payload,
                model=AlertRuleView,
            ),
        )

    def set_alert_enabled(self, project_id: UUID, rule_id: UUID, *, enabled: bool) -> AlertRuleView:
        action = "enable" if enabled else "disable"
        return cast(
            AlertRuleView,
            self._mutate(
                "POST",
                f"/api/v1/alerts/{rule_id}/{action}",
                params={"project_id": str(project_id)},
                model=AlertRuleView,
            ),
        )

    def test_alert_channels(self, payload: Mapping[str, object]) -> dict[str, dict[str, object]]:
        return cast(
            dict[str, dict[str, object]],
            self._mutate(
                "POST",
                "/api/v1/alerts/test",
                body=payload,
                model=dict[str, dict[str, object]],
            ),
        )

    def list_incidents(
        self,
        project_id: UUID,
        *,
        page: int = 1,
        page_size: int = 50,
    ) -> IncidentPage:
        return cast(
            IncidentPage,
            self._get(
                "/api/v1/incidents",
                IncidentPage,
                params={"project_id": str(project_id), "page": page, "page_size": page_size},
            ),
        )

    def acknowledge_incident(self, project_id: UUID, incident_id: UUID) -> IncidentView:
        return cast(
            IncidentView,
            self._mutate(
                "POST",
                f"/api/v1/incidents/{incident_id}/acknowledge",
                params={"project_id": str(project_id)},
                model=IncidentView,
            ),
        )

    def list_notification_deliveries(
        self,
        project_id: UUID,
        *,
        page: int = 1,
        page_size: int = 100,
    ) -> DeliveryPage:
        return cast(
            DeliveryPage,
            self._get(
                "/api/v1/notification-deliveries",
                DeliveryPage,
                params={"project_id": str(project_id), "page": page, "page_size": page_size},
            ),
        )

    def list_pricing(self) -> list[PricingRateView]:
        return cast(list[PricingRateView], self._get("/api/v1/pricing", list[PricingRateView]))

    def sync_pricing(self) -> dict[str, int | str]:
        return cast(
            dict[str, int | str],
            self._mutate("POST", "/api/v1/pricing/sync", model=dict[str, int | str]),
        )

    def _cache_key(self, path: str, params: Mapping[str, QueryValue] | None) -> str:
        encoded = "&".join(f"{key}={value}" for key, value in sorted((params or {}).items()))
        return f"{path}?{encoded}"

    def _get(
        self,
        path: str,
        model: Any,
        *,
        params: Mapping[str, QueryValue] | None = None,
        cache: bool = True,
    ) -> object:
        key = self._cache_key(path, params)
        now = self._clock()
        cached = self._cache.get(key) if cache else None
        if cached is not None and now - cached.fetched_at <= self.cache_seconds:
            return cached.value
        try:
            payload = self._request_json("GET", path, params=params)
            value = self._validate(model, payload)
        except DashboardApiError:
            if cached is not None:
                self._stale_read = True
                return cached.value
            raise
        if cache and self.cache_seconds > 0:
            self._cache[key] = _CacheEntry(value=value, fetched_at=now)
        return value

    def _get_quality_cost(self, params: Mapping[str, QueryValue]) -> QualityCostResult:
        path = "/api/v1/analytics/quality-cost"
        key = self._cache_key(path, params)
        now = self._clock()
        cached = self._cache.get(key)
        if cached is not None and now - cached.fetched_at <= self.cache_seconds:
            return cast(QualityCostResult, cached.value)
        try:
            response = self._request_response("GET", path, params=params)
            payload = self._response_json(response)
            items = self._validate(list[QualityCostPoint], payload)
            try:
                result_limit = int(response.headers["x-traceledger-result-limit"])
                result_count = int(response.headers["x-traceledger-result-count"])
                truncated_header = response.headers["x-traceledger-result-truncated"].lower()
            except (KeyError, ValueError) as error:
                raise DashboardApiError(
                    "The API returned incomplete result-bound metadata.",
                    code="invalid_response",
                ) from error
            if truncated_header not in {"true", "false"}:
                raise DashboardApiError(
                    "The API returned invalid result-bound metadata.",
                    code="invalid_response",
                )
            result = cast(
                QualityCostResult,
                self._validate(
                    QualityCostResult,
                    {
                        "items": items,
                        "limit": result_limit,
                        "count": result_count,
                        "truncated": truncated_header == "true",
                    },
                ),
            )
        except DashboardApiError:
            if cached is not None:
                self._stale_read = True
                return cast(QualityCostResult, cached.value)
            raise
        if self.cache_seconds > 0:
            self._cache[key] = _CacheEntry(value=result, fetched_at=now)
        return result

    def _mutate(
        self,
        method: str,
        path: str,
        *,
        model: Any,
        params: Mapping[str, QueryValue] | None = None,
        body: Mapping[str, object] | None = None,
    ) -> object:
        payload = self._request_json(method, path, params=params, body=body)
        value = self._validate(model, payload)
        self.clear_cache()
        return value

    @staticmethod
    def _validate(model: Any, payload: object) -> object:
        try:
            return TypeAdapter(model).validate_python(payload)
        except ValidationError as error:
            raise DashboardApiError(
                "The API returned data in an unexpected format.",
                code="invalid_response",
            ) from error

    def _request_json(
        self,
        method: str,
        path: str,
        *,
        params: Mapping[str, QueryValue] | None = None,
        body: Mapping[str, object] | None = None,
    ) -> object:
        response = self._request_response(method, path, params=params, body=body)
        return self._response_json(response)

    def _request_response(
        self,
        method: str,
        path: str,
        *,
        params: Mapping[str, QueryValue] | None = None,
        body: Mapping[str, object] | None = None,
    ) -> httpx.Response:
        attempts = self.max_read_retries + 1 if method == "GET" else 1
        response: httpx.Response | None = None
        for attempt in range(attempts):
            try:
                response = self._client.request(method, path, params=params, json=body)
            except (httpx.ConnectError, httpx.TimeoutException) as error:
                if method == "GET" and attempt + 1 < attempts:
                    self._sleep(0.05 * (2**attempt))
                    continue
                code = "timeout" if isinstance(error, httpx.TimeoutException) else "unavailable"
                message = (
                    "The API took too long to respond."
                    if code == "timeout"
                    else "The API is unavailable. Check that the service is running."
                )
                raise DashboardApiError(message, code=code, retryable=True) from error
            except httpx.TransportError as error:
                raise DashboardApiError(
                    "The API connection was interrupted.",
                    code="unavailable",
                    retryable=True,
                ) from error
            if (
                response.status_code in {502, 503, 504}
                and method == "GET"
                and attempt + 1 < attempts
            ):
                self._sleep(0.05 * (2**attempt))
                continue
            break
        if response is None:
            raise DashboardApiError("The API is unavailable.", code="unavailable")
        if not response.is_success:
            self._raise_for_status(response)
        return response

    @staticmethod
    def _response_json(response: httpx.Response) -> object:
        try:
            return response.json()
        except ValueError as error:
            raise DashboardApiError(
                "The API returned a response that could not be read.",
                code="invalid_response",
                status_code=response.status_code,
            ) from error

    @staticmethod
    def _raise_for_status(response: httpx.Response) -> None:
        message = "The API request could not be completed."
        code = "http_error"
        request_id = response.headers.get("x-request-id")
        try:
            payload = response.json()
            if isinstance(payload, Mapping):
                error = payload.get("error")
                if isinstance(error, Mapping):
                    message = _sanitize(error.get("message"), fallback=message)
                    candidate_code = error.get("code")
                    if isinstance(candidate_code, str):
                        code = candidate_code
                    candidate_id = error.get("request_id")
                    if isinstance(candidate_id, str):
                        request_id = candidate_id
        except ValueError:
            pass
        raise DashboardApiError(
            message,
            code=code,
            status_code=response.status_code,
            request_id=request_id,
            retryable=response.status_code in {429, 502, 503, 504},
        )


__all__ = [
    "DEFAULT_TIMEOUT",
    "DashboardApiClient",
    "DashboardApiError",
    "PricingRateView",
    "QualityCostPoint",
    "QualityCostResult",
    "QueryValue",
]
