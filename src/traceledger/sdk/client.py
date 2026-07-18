"""Synchronous, timeout-bounded TraceLedger ingestion client."""

from __future__ import annotations

import logging
import re
import threading
import time
from collections import deque
from collections.abc import Callable, Mapping, Sequence
from datetime import datetime
from types import MappingProxyType
from typing import Literal, cast
from urllib.parse import urlsplit
from uuid import UUID

import httpx

from traceledger.sdk.instrumentation import Observation
from traceledger.sdk.types import DeliveryReceipt, TraceEvent, utc_now

DEFAULT_TIMEOUT = httpx.Timeout(connect=3.0, read=10.0, write=10.0, pool=3.0)
_MAX_BATCH_SIZE = 500
_MAX_ERROR_LENGTH = 240
_SENSITIVE_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"(?i)\b(?:authorization|x-api-key)\s*[:=]\s*(?:bearer\s+)?\S+"),
    re.compile(r"(?i)\b(?:api[_-]?key|token|secret|password)=([^\s&]+)"),
    re.compile(r"(?i)https?://[^/@\s]+@"),
    re.compile(r"\btlk_[A-Za-z0-9_-]{8,}\b"),
    re.compile(r"\bsk-[A-Za-z0-9_-]{8,}\b"),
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


class TraceLedgerError(RuntimeError):
    """A safe SDK failure whose text is suitable for application logs."""

    def __init__(
        self,
        message: str,
        *,
        code: str,
        status_code: int | None = None,
        request_id: str | None = None,
        retryable: bool = False,
    ) -> None:
        safe_message = _sanitize(message, fallback="TraceLedger could not deliver telemetry.")
        super().__init__(safe_message)
        self.message = safe_message
        self.code = code
        self.status_code = status_code
        self.request_id = request_id
        self.retryable = retryable


def _string(payload: Mapping[str, object], key: str) -> str | None:
    value = payload.get(key)
    return value if isinstance(value, str) else None


def _count(payload: Mapping[str, object], key: str) -> int:
    value = payload.get(key)
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else 0


def _safe_value(value: object) -> object:
    if isinstance(value, str):
        return _sanitize(value, fallback="")
    if isinstance(value, Mapping):
        return {str(key): _safe_value(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_safe_value(item) for item in value]
    if value is None or isinstance(value, (bool, int, float)):
        return value
    return "[unavailable]"


def _safe_payload(payload: Mapping[str, object]) -> Mapping[str, object]:
    return MappingProxyType({str(key): _safe_value(value) for key, value in payload.items()})


class TraceLedgerClient:
    """Send content-free observations to a TraceLedger project.

    Direct delivery is the default. Set ``buffered=True`` to queue observations
    and flush them in bounded batches. The client never retries after a response,
    read timeout, or write failure because server receipt would be ambiguous.
    """

    def __init__(
        self,
        base_url: str,
        api_key: str | None = None,
        *,
        enabled: bool = True,
        buffered: bool = False,
        max_queue_size: int = 1_000,
        batch_size: int = 100,
        max_connect_retries: int = 1,
        retry_backoff_seconds: float = 0.05,
        timeout: httpx.Timeout = DEFAULT_TIMEOUT,
        transport: httpx.BaseTransport | None = None,
        raise_on_error: bool = False,
        flush_on_close: bool = True,
        logger: logging.Logger | None = None,
        wall_clock: Callable[[], datetime] = utc_now,
        monotonic_ns: Callable[[], int] = time.perf_counter_ns,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._base_url = self._validate_base_url(base_url)
        if enabled and (api_key is None or not api_key.strip()):
            raise ValueError("An ingestion API key is required when the SDK is enabled.")
        if not 1 <= max_queue_size <= 100_000:
            raise ValueError("max_queue_size must be between 1 and 100000.")
        if not 1 <= batch_size <= _MAX_BATCH_SIZE:
            raise ValueError("batch_size must be between 1 and 500.")
        if not 0 <= max_connect_retries <= 3:
            raise ValueError("max_connect_retries must be between 0 and 3.")
        if retry_backoff_seconds < 0:
            raise ValueError("retry_backoff_seconds cannot be negative.")

        self.enabled = enabled
        self.buffered = buffered
        self.raise_on_error = raise_on_error
        self.flush_on_close = flush_on_close
        self.batch_size = batch_size
        self.max_connect_retries = max_connect_retries
        self.retry_backoff_seconds = retry_backoff_seconds
        self._sleep = sleep
        self._wall_clock_fn = wall_clock
        self._monotonic_ns_fn = monotonic_ns
        self._logger = logger or logging.getLogger("traceledger.sdk")
        self._queue: deque[TraceEvent] = deque(maxlen=max_queue_size)
        self._queue_lock = threading.Lock()
        self.dropped_events = 0
        self.last_error: TraceLedgerError | Exception | None = None
        self._closed = False
        headers = {"Accept": "application/json"}
        if enabled:
            headers["Authorization"] = f"Bearer {api_key}"
        self._client = httpx.Client(
            base_url=self._base_url,
            headers=headers,
            timeout=timeout,
            transport=transport,
            follow_redirects=False,
        )

    @staticmethod
    def _validate_base_url(base_url: str) -> str:
        clean = base_url.strip().rstrip("/")
        parsed = urlsplit(clean)
        if parsed.scheme not in {"http", "https"} or not parsed.hostname:
            raise ValueError("base_url must be an absolute HTTP or HTTPS URL.")
        if parsed.username or parsed.password or parsed.query or parsed.fragment:
            raise ValueError("base_url cannot contain credentials, a query, or a fragment.")
        return clean

    def __repr__(self) -> str:
        return (
            f"TraceLedgerClient(base_url={self._base_url!r}, enabled={self.enabled!r}, "
            f"buffered={self.buffered!r})"
        )

    @property
    def timeout(self) -> httpx.Timeout:
        return self._client.timeout

    @property
    def queue_size(self) -> int:
        with self._queue_lock:
            return len(self._queue)

    def __enter__(self) -> TraceLedgerClient:
        return self

    def __exit__(self, *_args: object) -> None:
        active_error = len(_args) > 1 and _args[1] is not None
        try:
            self.close()
        except TraceLedgerError:
            if not active_error:
                raise

    def close(self) -> None:
        if self._closed:
            return
        pending_error: TraceLedgerError | None = None
        if self.enabled and self.buffered and self.flush_on_close and self.queue_size:
            try:
                self.flush()
            except TraceLedgerError as error:
                self._remember_export_error(error)
                pending_error = error
        self._client.close()
        self._closed = True
        if pending_error is not None and self.raise_on_error:
            raise pending_error

    def _ensure_open(self) -> None:
        if self._closed:
            raise TraceLedgerError("The TraceLedger client is closed.", code="closed")

    def observe(
        self,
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
    ) -> Observation:
        self._ensure_open()
        return Observation(
            self,
            provider=provider,
            model=model,
            operation=operation,
            environment=environment,
            feature=feature,
            team=team,
            event_id=event_id,
            trace_id=trace_id,
            span_id=span_id,
            parent_span_id=parent_span_id,
            session_hash=session_hash,
            user_hash=user_hash,
            tags=tags,
        )

    def record(self, event: TraceEvent) -> DeliveryReceipt:
        """Synchronously deliver one event and validate its receipt."""

        self._ensure_open()
        if not self.enabled:
            return DeliveryReceipt(status="disabled", event_id=event.event_id)
        payload = self._request_json("/api/v1/events", event.to_payload())
        return self._single_receipt(payload, fallback_event_id=event.event_id)

    def send(self, event: TraceEvent) -> DeliveryReceipt:
        """Alias for :meth:`record` for exporter-style integrations."""

        return self.record(event)

    def record_batch(self, events: Sequence[TraceEvent]) -> DeliveryReceipt:
        """Synchronously deliver up to 500 events in one request."""

        self._ensure_open()
        materialized = list(events)
        if not 1 <= len(materialized) <= _MAX_BATCH_SIZE:
            raise ValueError("A batch must contain between 1 and 500 events.")
        if not self.enabled:
            return DeliveryReceipt(status="disabled")
        payload = self._request_json(
            "/api/v1/events/batch",
            {"events": [event.to_payload() for event in materialized]},
        )
        accepted = _count(payload, "accepted")
        duplicates = _count(payload, "duplicates")
        rejected = _count(payload, "rejected")
        receipts = payload.get("receipts")
        if not isinstance(receipts, list) or len(receipts) != len(materialized):
            raise TraceLedgerError(
                "TraceLedger returned an inconsistent batch receipt.",
                code="invalid_response",
            )
        item_receipts: list[DeliveryReceipt] = []
        for item, event in zip(receipts, materialized, strict=True):
            if not isinstance(item, Mapping):
                raise TraceLedgerError(
                    "TraceLedger returned an invalid item receipt.",
                    code="invalid_response",
                )
            item_receipts.append(
                self._single_receipt(
                    cast(Mapping[str, object], item), fallback_event_id=event.event_id
                )
            )
        observed_counts = (
            sum(item.status == "accepted" for item in item_receipts),
            sum(item.status == "duplicate" for item in item_receipts),
            sum(item.status == "rejected" for item in item_receipts),
        )
        if (accepted, duplicates, rejected) != observed_counts:
            raise TraceLedgerError(
                "TraceLedger returned an inconsistent batch receipt.",
                code="invalid_response",
            )
        status: Literal["accepted", "duplicate", "rejected", "partial"]
        populated = sum(value > 0 for value in (accepted, duplicates, rejected))
        if populated > 1:
            status = "partial"
        elif accepted:
            status = "accepted"
        elif duplicates:
            status = "duplicate"
        else:
            status = "rejected"
        request_id: str | None = None
        for item in item_receipts:
            if item.request_id is not None:
                request_id = item.request_id
                break
        return DeliveryReceipt(
            status=status,
            accepted=accepted,
            duplicates=duplicates,
            rejected=rejected,
            request_id=request_id,
            items=tuple(item_receipts),
            payload=_safe_payload(payload),
        )

    def send_batch(self, events: Sequence[TraceEvent]) -> DeliveryReceipt:
        """Alias for :meth:`record_batch` for exporter-style integrations."""

        return self.record_batch(events)

    def enqueue(self, event: TraceEvent) -> bool:
        """Queue an event without blocking; return ``False`` rather than dropping silently."""

        self._ensure_open()
        if not self.enabled:
            return True
        with self._queue_lock:
            if len(self._queue) == self._queue.maxlen:
                self.dropped_events += 1
                self._logger.warning("TraceLedger telemetry queue is full; event was not queued.")
                return False
            self._queue.append(event)
        return True

    def flush(self) -> list[DeliveryReceipt]:
        """Deliver queued events in bounded batches, preserving a failed batch for retry."""

        self._ensure_open()
        if not self.enabled:
            with self._queue_lock:
                self._queue.clear()
            return []
        receipts: list[DeliveryReceipt] = []
        while True:
            with self._queue_lock:
                batch = list(self._queue)[: self.batch_size]
            if not batch:
                return receipts
            receipt = self.record_batch(batch)
            with self._queue_lock:
                for event in batch:
                    if self._queue and self._queue[0].event_id == event.event_id:
                        self._queue.popleft()
                    else:
                        break
            receipts.append(receipt)

    def _deliver_observation(self, event: TraceEvent) -> DeliveryReceipt:
        if not self.enabled:
            return DeliveryReceipt(status="disabled", event_id=event.event_id)
        if not self.buffered:
            return self.record(event)
        if self.enqueue(event):
            return DeliveryReceipt(status="queued", event_id=event.event_id)
        return DeliveryReceipt(status="rejected", event_id=event.event_id, rejected=1)

    def _wall_clock(self) -> datetime:
        return self._wall_clock_fn()

    def _monotonic_ns(self) -> int:
        return self._monotonic_ns_fn()

    def _remember_export_error(self, error: Exception) -> None:
        self.last_error = error
        code = error.code if isinstance(error, TraceLedgerError) else "unexpected_error"
        self._logger.warning("TraceLedger telemetry export failed (%s).", code)

    def _request_json(self, path: str, body: Mapping[str, object]) -> Mapping[str, object]:
        response: httpx.Response | None = None
        for attempt in range(self.max_connect_retries + 1):
            try:
                response = self._client.post(path, json=dict(body))
                break
            except (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout) as error:
                if attempt >= self.max_connect_retries:
                    raise TraceLedgerError(
                        "TraceLedger could not be reached.",
                        code="connection",
                        retryable=True,
                    ) from error
                self._sleep(self.retry_backoff_seconds * (2**attempt))
            except httpx.TimeoutException as error:
                raise TraceLedgerError(
                    "TraceLedger did not respond before the request timeout.",
                    code="timeout",
                ) from error
            except httpx.TransportError as error:
                raise TraceLedgerError(
                    "TraceLedger could not confirm telemetry delivery.",
                    code="transport",
                ) from error
        if response is None:
            raise TraceLedgerError("TraceLedger could not be reached.", code="connection")
        if not response.is_success:
            self._raise_for_status(response)
        try:
            payload = response.json()
        except ValueError as error:
            raise TraceLedgerError(
                "TraceLedger returned a response that could not be read.",
                code="invalid_response",
                status_code=response.status_code,
            ) from error
        if not isinstance(payload, Mapping):
            raise TraceLedgerError(
                "TraceLedger returned an unexpected response.",
                code="invalid_response",
                status_code=response.status_code,
            )
        return cast(Mapping[str, object], payload)

    @staticmethod
    def _raise_for_status(response: httpx.Response) -> None:
        payload: Mapping[str, object] = {}
        try:
            candidate = response.json()
            if isinstance(candidate, Mapping):
                payload = cast(Mapping[str, object], candidate)
        except ValueError:
            pass
        nested = payload.get("error")
        error_payload = (
            cast(Mapping[str, object], nested) if isinstance(nested, Mapping) else payload
        )
        message = (
            _string(error_payload, "error_message")
            or _string(error_payload, "detail")
            or _string(error_payload, "message")
            or "TraceLedger rejected the telemetry request."
        )
        code = (
            _string(error_payload, "error_code") or _string(error_payload, "code") or "http_error"
        )
        request_id = _string(error_payload, "request_id") or response.headers.get("x-request-id")
        raise TraceLedgerError(
            message,
            code=code,
            status_code=response.status_code,
            request_id=request_id,
            retryable=response.status_code in {429, 502, 503, 504},
        )

    @staticmethod
    def _single_receipt(
        payload: Mapping[str, object], *, fallback_event_id: UUID
    ) -> DeliveryReceipt:
        status_value = payload.get("status")
        if status_value not in {"accepted", "duplicate", "rejected"}:
            raise TraceLedgerError(
                "TraceLedger returned an unexpected event receipt.",
                code="invalid_response",
            )
        event_id_value = payload.get("event_id")
        try:
            event_id = (
                UUID(str(event_id_value)) if event_id_value is not None else fallback_event_id
            )
        except ValueError as error:
            raise TraceLedgerError(
                "TraceLedger returned an invalid event identifier.",
                code="invalid_response",
            ) from error
        if event_id != fallback_event_id:
            raise TraceLedgerError(
                "TraceLedger returned a receipt for a different event.",
                code="invalid_response",
            )
        return DeliveryReceipt(
            status=cast(Literal["accepted", "duplicate", "rejected"], status_value),
            event_id=event_id,
            accepted=1 if status_value == "accepted" else 0,
            duplicates=1 if status_value == "duplicate" else 0,
            rejected=1 if status_value == "rejected" else 0,
            request_id=_string(payload, "request_id"),
            pricing_status=cast(
                Literal["priced", "unpriced", "provider_reported"] | None,
                payload.get("pricing_status")
                if payload.get("pricing_status") in {"priced", "unpriced", "provider_reported"}
                else None,
            ),
            error_code=_string(payload, "error_code"),
            error_message=(_sanitize(_string(payload, "error_message"), fallback="") or None),
            payload=_safe_payload(payload),
        )


__all__ = ["DEFAULT_TIMEOUT", "TraceLedgerClient", "TraceLedgerError"]
