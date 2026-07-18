from __future__ import annotations

import pytest
from pydantic import ValidationError

from traceledger.domain.projects import APIKeyCreate, BudgetCreate, BudgetUpdate, ProjectCreate


def test_budget_limit_matches_postgresql_bigint_boundaries() -> None:
    assert (
        BudgetCreate(name="Boundary", limit_microusd=9_223_372_036_854_775_807).limit_microusd
        == 9_223_372_036_854_775_807
    )
    assert (
        BudgetUpdate(limit_microusd=9_223_372_036_854_775_807).limit_microusd
        == 9_223_372_036_854_775_807
    )

    with pytest.raises(ValidationError, match="less than or equal to 9223372036854775807"):
        BudgetCreate(name="Overflow", limit_microusd=9_223_372_036_854_775_808)
    with pytest.raises(ValidationError, match="less than or equal to 9223372036854775807"):
        BudgetUpdate(limit_microusd=9_223_372_036_854_775_808)


@pytest.mark.parametrize(
    ("model", "payload"),
    [
        (ProjectCreate, {"name": "Project", "slug": "project", "unexpected": True}),
        (APIKeyCreate, {"name": "Key", "scopes": ["ingest"], "unexpected": True}),
        (BudgetCreate, {"name": "Budget", "limit_microusd": 1, "unexpected": True}),
        (BudgetUpdate, {"enabled": True, "unexpected": True}),
    ],
)
def test_public_mutation_models_reject_extra_fields(
    model: type[ProjectCreate] | type[APIKeyCreate] | type[BudgetCreate] | type[BudgetUpdate],
    payload: dict[str, object],
) -> None:
    with pytest.raises(ValidationError, match="Extra inputs are not permitted"):
        model.model_validate(payload)
