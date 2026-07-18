"""Versioned pricing catalog inspection and refresh."""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from fastapi import APIRouter, Depends
from pydantic import AwareDatetime, BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from traceledger.api.dependencies import get_container, get_session, require_admin
from traceledger.container import Container
from traceledger.db.models import PricingRateRecord
from traceledger.services.pricing import load_catalog, sync_catalog

router = APIRouter(
    prefix="/api/v1/pricing",
    tags=["pricing"],
    dependencies=[Depends(require_admin)],
)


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


@router.get("", response_model=list[PricingRateView], operation_id="list_pricing")
def pricing(session: Session = Depends(get_session)) -> list[PricingRateView]:
    records = session.scalars(
        select(PricingRateRecord).order_by(
            PricingRateRecord.provider,
            PricingRateRecord.model,
            PricingRateRecord.effective_from.desc(),
        )
    ).all()
    return [PricingRateView.model_validate(record, from_attributes=True) for record in records]


@router.post("/sync", operation_id="sync_pricing_catalog")
def refresh_pricing(
    session: Session = Depends(get_session),
    container: Container = Depends(get_container),
) -> dict[str, int | str]:
    rates = load_catalog(container.settings.pricing_catalog_path)
    changed = sync_catalog(session, rates)
    return {"status": "synced", "rates": changed}
