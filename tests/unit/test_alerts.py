from __future__ import annotations

import pytest
from pydantic import ValidationError

from traceledger.domain.alerts import AlertObservation, AlertRuleSpec, evaluate_alert
from traceledger.domain.limits import POSTGRES_BIGINT_MAX, POSTGRES_INTEGER_MAX


def test_spend_spike_requires_multiplier_and_absolute_increase() -> None:
    rule = AlertRuleSpec(
        name="Hourly spend spike",
        metric="spend_spike",
        threshold=2_000_000,
        baseline_multiplier=2.0,
        minimum_increase=2_000_000,
        minimum_samples=5,
    )

    below_multiplier = evaluate_alert(
        rule,
        AlertObservation(value=5_000_000, baseline_value=3_000_000, sample_size=100),
    )
    below_increase = evaluate_alert(
        rule,
        AlertObservation(value=2_500_000, baseline_value=1_200_000, sample_size=100),
    )
    triggered = evaluate_alert(
        rule,
        AlertObservation(value=5_500_000, baseline_value=2_000_000, sample_size=100),
    )

    assert below_multiplier.reason == "below_multiplier"
    assert below_increase.reason == "below_minimum_increase"
    assert triggered.triggered is True


def test_rule_requires_minimum_sample_size() -> None:
    rule = AlertRuleSpec(
        name="Error rate",
        metric="error_rate",
        threshold=0.05,
        minimum_samples=20,
    )

    decision = evaluate_alert(rule, AlertObservation(value=0.5, sample_size=19))

    assert decision.triggered is False
    assert decision.reason == "insufficient_samples"


def test_quality_drop_uses_below_operator() -> None:
    rule = AlertRuleSpec(
        name="Feedback degradation",
        metric="feedback_score",
        threshold=0.6,
        operator="below",
        minimum_samples=10,
    )

    assert evaluate_alert(rule, AlertObservation(value=0.59, sample_size=10)).triggered is True
    assert evaluate_alert(rule, AlertObservation(value=0.60, sample_size=10)).triggered is False


def test_disabled_rule_never_triggers() -> None:
    rule = AlertRuleSpec(
        name="Disabled latency rule",
        metric="p95_latency_ms",
        threshold=500,
        enabled=False,
        minimum_samples=1,
    )

    decision = evaluate_alert(rule, AlertObservation(value=10_000, sample_size=100))

    assert decision.reason == "rule_disabled"


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"threshold": float("nan")}, "finite number"),
        ({"threshold": float("inf")}, "finite number"),
        ({"threshold": -1}, "threshold must be nonnegative"),
        ({"threshold": POSTGRES_BIGINT_MAX + 1}, "threshold cannot exceed"),
        (
            {"metric": "p95_latency_ms", "threshold": 86_400_001},
            "p95_latency_ms threshold cannot exceed",
        ),
        ({"metric": "error_rate", "threshold": 1.01}, "between 0 and 1"),
        ({"metric": "feedback_score", "threshold": -1.01}, "between -1 and 1"),
        (
            {"metric": "spend_spike", "operator": "below"},
            "supports only the above operator",
        ),
        (
            {"metric": "error_rate", "threshold": 0.05, "baseline_multiplier": 2.0},
            "baseline settings apply only",
        ),
        (
            {"metric": "spend_spike", "minimum_increase": POSTGRES_BIGINT_MAX + 1},
            "minimum_increase cannot exceed",
        ),
        ({"channels": ["email", "email"]}, "channels must be unique"),
        (
            {"minimum_samples": POSTGRES_INTEGER_MAX + 1},
            "less than or equal to 2147483647",
        ),
        ({"threshold_typo": 1}, "Extra inputs are not permitted"),
    ],
)
def test_rule_contract_rejects_invalid_or_persistence_unsafe_values(
    overrides: dict[str, object],
    message: str,
) -> None:
    payload: dict[str, object] = {
        "name": "Bounded alert",
        "metric": "total_cost_microusd",
        "threshold": 100,
    }
    payload.update(overrides)

    with pytest.raises(ValidationError, match=message):
        AlertRuleSpec.model_validate(payload)


def test_alert_sample_counts_match_postgresql_integer_storage() -> None:
    with pytest.raises(ValidationError, match="less than or equal to 2147483647"):
        AlertObservation(value=1, sample_size=POSTGRES_INTEGER_MAX + 1)


def test_spend_spike_honors_an_explicit_zero_minimum_increase() -> None:
    rule = AlertRuleSpec(
        name="Multiplier only",
        metric="spend_spike",
        threshold=1_000,
        baseline_multiplier=2,
        minimum_increase=0,
        minimum_samples=1,
    )

    decision = evaluate_alert(
        rule,
        AlertObservation(value=20, baseline_value=10, sample_size=1),
    )

    assert decision.triggered is True
