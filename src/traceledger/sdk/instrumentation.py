"""Context-manager instrumentation and provider usage normalization."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime
from types import TracebackType
from typing import Literal, Protocol
from uuid import UUID, uuid4

from traceledger.sdk.types import (
    DeliveryReceipt,
    EventStatus,
    QualitySignal,
    TokenUsage,
    TraceEvent,
)


class _ObservationExporter(Protocol):
    raise_on_error: bool

    def _monotonic_ns(self) -> int: ...

    def _wall_clock(self) -> datetime: ...

    def _deliver_observation(self, event: TraceEvent) -> DeliveryReceipt: ...

    def _remember_export_error(self, error: Exception) -> None: ...


def _read(value: object, key: str) -> object | None:
    if isinstance(value, Mapping):
        return value.get(key)
    return getattr(value, key, None)


def _integer(value: object | None) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int) and value >= 0:
        return value
    return None


def usage_from_response(response: object) -> TokenUsage:
    """Normalize OpenAI-compatible, Anthropic-style, or mapping usage objects."""

    usage = _read(response, "usage")
    if usage is None:
        raise ValueError("The provider response does not include usage data.")

    input_tokens = _integer(_read(usage, "input_tokens"))
    if input_tokens is None:
        input_tokens = _integer(_read(usage, "prompt_tokens")) or 0

    output_tokens = _integer(_read(usage, "output_tokens"))
    if output_tokens is None:
        output_tokens = _integer(_read(usage, "completion_tokens")) or 0

    input_details = _read(usage, "input_tokens_details")
    prompt_details = _read(usage, "prompt_tokens_details")
    output_details = _read(usage, "output_tokens_details")
    completion_details = _read(usage, "completion_tokens_details")
    cached_input_tokens = (
        _integer(_read(input_details, "cached_tokens"))
        or _integer(_read(prompt_details, "cached_tokens"))
        or _integer(_read(usage, "cache_read_input_tokens"))
        or 0
    )
    reasoning_tokens = (
        _integer(_read(output_details, "reasoning_tokens"))
        or _integer(_read(completion_details, "reasoning_tokens"))
        or 0
    )
    total_tokens = _integer(_read(usage, "total_tokens"))
    return TokenUsage(
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        cached_input_tokens=cached_input_tokens,
        reasoning_tokens=reasoning_tokens,
        total_tokens=total_tokens,
    )


def classify_exception(error: BaseException) -> str:
    """Return a stable, content-free failure category for common provider errors."""

    name = type(error).__name__.casefold()
    status_code = _integer(getattr(getattr(error, "response", None), "status_code", None))
    if status_code == 401 or status_code == 403 or "authentication" in name:
        return "authentication"
    if status_code == 429 or "ratelimit" in name or "rate_limit" in name:
        return "rate_limit"
    if status_code is not None and status_code >= 500:
        return "provider_unavailable"
    if "timeout" in name:
        return "timeout"
    if "connection" in name or "connect" in name:
        return "connection"
    if isinstance(error, (ValueError, TypeError)):
        return "invalid_request"
    return "provider_error"


class Observation:
    """Mutable request span that emits one immutable :class:`TraceEvent` on exit."""

    def __init__(
        self,
        exporter: _ObservationExporter,
        *,
        provider: str,
        model: str,
        operation: str,
        environment: str = "production",
        feature: str | None = None,
        team: str | None = None,
        event_id: UUID | str | None = None,
        trace_id: str | None = None,
        span_id: str | None = None,
        parent_span_id: str | None = None,
        session_hash: str | None = None,
        user_hash: str | None = None,
        tags: Mapping[str, str] | None = None,
    ) -> None:
        self._exporter = exporter
        self.provider = provider
        self.model = model
        self.operation = operation
        self.environment = environment
        self.feature = feature
        self.team = team
        self.event_id = UUID(str(event_id)) if event_id is not None else uuid4()
        self.trace_id = trace_id
        self.span_id = span_id
        self.parent_span_id = parent_span_id
        self.session_hash = session_hash
        self.user_hash = user_hash
        self.tags = dict(tags or {})
        self.usage = TokenUsage()
        self.status: EventStatus = "success"
        self.error_type: str | None = None
        self.time_to_first_token_ms: int | None = None
        self.provider_cost_microusd: int | None = None
        self.quality_signals: list[QualitySignal] = []
        self.prompt_hash: str | None = None
        self.response_hash: str | None = None
        self.delivery: DeliveryReceipt | None = None
        self.export_error: Exception | None = None
        self.event: TraceEvent | None = None
        self._started_at = exporter._wall_clock()
        self._started_ns = exporter._monotonic_ns()
        self._finished = False

    def __enter__(self) -> Observation:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        _traceback: TracebackType | None,
    ) -> Literal[False]:
        if self._finished:
            return False
        self._finished = True
        ended_at = self._exporter._wall_clock()
        latency_ms = max(0, round((self._exporter._monotonic_ns() - self._started_ns) / 1_000_000))
        if exc is not None:
            self.status = "error"
            self.error_type = classify_exception(exc)
        elif self.status == "error" and self.error_type is None:
            self.error_type = "provider_error"

        try:
            self.event = TraceEvent(
                event_id=self.event_id,
                started_at=self._started_at,
                ended_at=ended_at,
                provider=self.provider,
                model=self.model,
                operation=self.operation,
                environment=self.environment,
                feature=self.feature,
                team=self.team,
                status=self.status,
                error_type=self.error_type,
                usage=self.usage,
                latency_ms=latency_ms,
                time_to_first_token_ms=self.time_to_first_token_ms,
                trace_id=self.trace_id,
                span_id=self.span_id,
                parent_span_id=self.parent_span_id,
                session_hash=self.session_hash,
                user_hash=self.user_hash,
                prompt_hash=self.prompt_hash,
                response_hash=self.response_hash,
                provider_cost_microusd=self.provider_cost_microusd,
                tags=self.tags,
                quality_signals=tuple(self.quality_signals),
            )
            self.delivery = self._exporter._deliver_observation(self.event)
        except Exception as export_error:
            self.export_error = export_error
            self._exporter._remember_export_error(export_error)
            if exc is None and self._exporter.raise_on_error:
                raise
        return False

    def set_usage(
        self,
        *,
        input_tokens: int,
        output_tokens: int,
        cached_input_tokens: int = 0,
        reasoning_tokens: int = 0,
        total_tokens: int | None = None,
    ) -> None:
        self.usage = TokenUsage(
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            cached_input_tokens=cached_input_tokens,
            reasoning_tokens=reasoning_tokens,
            total_tokens=total_tokens,
        )

    def set_response(self, response: object) -> None:
        """Read token usage from a provider response without retaining its content."""

        self.usage = usage_from_response(response)

    def set_result(
        self,
        *,
        status: EventStatus = "success",
        error_type: str | None = None,
        time_to_first_token_ms: int | None = None,
        provider_cost_microusd: int | None = None,
    ) -> None:
        if status == "success" and error_type is not None:
            raise ValueError("Successful observations cannot include an error type.")
        self.status = status
        self.error_type = error_type
        self.time_to_first_token_ms = time_to_first_token_ms
        self.provider_cost_microusd = provider_cost_microusd

    def add_quality_signal(
        self,
        name: str,
        value: float,
        *,
        source: Literal["application", "evaluator", "user"] = "application",
        evaluator_version: str | None = None,
    ) -> None:
        """Attach a bounded, normalized quality signal without retaining content."""

        if len(self.quality_signals) >= 20:
            raise ValueError("At most 20 quality signals may be attached to an observation.")
        self.quality_signals.append(
            QualitySignal(
                name=name,
                value=value,
                source=source,
                evaluator_version=evaluator_version,
            )
        )

    def set_hashes(
        self,
        *,
        prompt_hash: str | None = None,
        response_hash: str | None = None,
    ) -> None:
        """Attach caller-generated irreversible hashes; raw content is never accepted."""

        self.prompt_hash = prompt_hash
        self.response_hash = response_hash


__all__ = ["Observation", "classify_exception", "usage_from_response"]
