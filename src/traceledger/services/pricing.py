"""Effective-dated pricing catalog loading and database lookup."""

from __future__ import annotations

from collections.abc import Iterable
from datetime import UTC, datetime
from importlib.resources import files
from pathlib import Path
from typing import Any
from uuid import UUID

import yaml
from sqlalchemy import Select, or_, select
from sqlalchemy.orm import Session

from traceledger.db.models import PricingRateRecord
from traceledger.domain.pricing import CostAttribution, PricingRate, TokenUsage, calculate_cost

DEFAULT_CATALOG_RESOURCE = "pricing_catalog.yaml"


def _parse_timestamp(raw: object, *, field: str) -> datetime:
    if not isinstance(raw, str):
        raise ValueError(f"{field} must be an ISO-8601 string")
    value = raw[:-1] + "+00:00" if raw.endswith("Z") else raw
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError(f"{field} must include a timezone")
    return parsed.astimezone(UTC)


def _required_int(item: dict[str, Any], field: str) -> int:
    value = item.get(field)
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{field} must be an integer")
    return value


def _optional_int(item: dict[str, Any], field: str) -> int | None:
    value = item.get(field)
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{field} must be an integer or null")
    return int(value)


def load_catalog(path: Path | None = None) -> list[PricingRate]:
    """Load the editable, versioned YAML starter catalog."""

    content = (
        path.read_text(encoding="utf-8")
        if path is not None
        else files("traceledger.data")
        .joinpath(DEFAULT_CATALOG_RESOURCE)
        .read_text(encoding="utf-8")
    )
    payload = yaml.safe_load(content)
    if not isinstance(payload, dict) or not isinstance(payload.get("rates"), list):
        raise ValueError("pricing catalog must contain a rates list")
    catalog_version = str(payload.get("version", "1"))
    result: list[PricingRate] = []
    for raw in payload["rates"]:
        if not isinstance(raw, dict):
            raise ValueError("every pricing rate must be a mapping")
        effective_to_raw = raw.get("effective_to")
        result.append(
            PricingRate(
                id=UUID(str(raw["id"])),
                provider=str(raw["provider"]).strip().lower(),
                model=str(raw["model"]).strip(),
                effective_from=_parse_timestamp(raw["effective_from"], field="effective_from"),
                effective_to=(
                    _parse_timestamp(effective_to_raw, field="effective_to")
                    if effective_to_raw is not None
                    else None
                ),
                input_microusd_per_million=_required_int(raw, "input_microusd_per_million"),
                output_microusd_per_million=_required_int(raw, "output_microusd_per_million"),
                cached_input_microusd_per_million=_optional_int(
                    raw, "cached_input_microusd_per_million"
                ),
                reasoning_microusd_per_million=_optional_int(raw, "reasoning_microusd_per_million"),
                source=str(raw.get("source", "editable starter catalog")),
                source_version=catalog_version,
            )
        )
    return result


def choose_effective_rate(
    rates: Iterable[PricingRate], *, provider: str, model: str, at: datetime
) -> PricingRate | None:
    """Choose the newest applicable exact provider/model rate."""

    candidates = [
        rate
        for rate in rates
        if rate.provider.casefold() == provider.casefold()
        and rate.model == model
        and rate.is_effective_at(at)
    ]
    return max(candidates, key=lambda rate: rate.effective_from, default=None)


def _effective_query(
    *, provider: str, model: str, at: datetime
) -> Select[tuple[PricingRateRecord]]:
    return (
        select(PricingRateRecord)
        .where(
            PricingRateRecord.provider == provider.lower(),
            PricingRateRecord.model == model,
            PricingRateRecord.effective_from <= at,
            or_(PricingRateRecord.effective_to.is_(None), PricingRateRecord.effective_to > at),
        )
        .order_by(PricingRateRecord.effective_from.desc())
        .limit(1)
    )


def get_effective_rate(
    session: Session, *, provider: str, model: str, at: datetime
) -> PricingRate | None:
    if at.tzinfo is None or at.utcoffset() is None:
        raise ValueError("pricing timestamp must include a timezone")
    record = session.scalar(_effective_query(provider=provider, model=model, at=at))
    return to_domain(record) if record is not None else None


def to_domain(record: PricingRateRecord) -> PricingRate:
    return PricingRate(
        id=record.id,
        provider=record.provider,
        model=record.model,
        effective_from=record.effective_from,
        effective_to=record.effective_to,
        input_microusd_per_million=record.input_microusd_per_million,
        output_microusd_per_million=record.output_microusd_per_million,
        cached_input_microusd_per_million=record.cached_input_microusd_per_million,
        reasoning_microusd_per_million=record.reasoning_microusd_per_million,
        source=record.source,
        source_version=record.source_version,
    )


def sync_catalog(session: Session, rates: Iterable[PricingRate]) -> int:
    """Idempotently insert or refresh catalog rows by immutable UUID."""

    changed = 0
    for rate in rates:
        record = session.get(PricingRateRecord, rate.id)
        if record is None:
            record = PricingRateRecord(id=rate.id)
            session.add(record)
        record.provider = rate.provider.lower()
        record.model = rate.model
        record.effective_from = rate.effective_from
        record.effective_to = rate.effective_to
        record.input_microusd_per_million = rate.input_microusd_per_million
        record.output_microusd_per_million = rate.output_microusd_per_million
        record.cached_input_microusd_per_million = rate.cached_input_microusd_per_million
        record.reasoning_microusd_per_million = rate.reasoning_microusd_per_million
        record.source = rate.source
        record.source_version = rate.source_version
        changed += 1
    session.flush()
    return changed


def attribute_cost(
    session: Session,
    *,
    provider: str,
    model: str,
    at: datetime,
    usage: TokenUsage,
    provider_cost_microusd: int | None = None,
) -> CostAttribution:
    """Resolve an effective rate and calculate one request's attributed cost."""

    rate = get_effective_rate(session, provider=provider, model=model, at=at)
    return calculate_cost(usage, rate, provider_cost_microusd=provider_cost_microusd)
