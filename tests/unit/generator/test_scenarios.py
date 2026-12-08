from pathlib import Path

import pytest
from pydantic import ValidationError

from dq_rca.domain import RootCause
from dq_rca.generator.scenario import ScenarioSpec, load_scenarios

EXPECTED_SCENARIOS = {
    "clean",
    "column_rename",
    "duplicate_load",
    "late_arrival",
    "partial_null_bug",
    "partner_feed_outage",
    "unit_change",
}


@pytest.fixture
def scenarios(repo_root: Path) -> dict[str, ScenarioSpec]:
    return load_scenarios(repo_root / "config" / "scenarios")


def test_repository_scenarios_load(scenarios: dict[str, ScenarioSpec]) -> None:
    assert set(scenarios) == EXPECTED_SCENARIOS


def test_expected_causes_are_domain_root_causes(scenarios: dict[str, ScenarioSpec]) -> None:
    # The generator writes plain strings (ADR-0016); they must map onto the domain enum.
    known = {cause.value for cause in RootCause} | {"none"}
    assert {spec.expected.cause for spec in scenarios.values()} <= known


def test_resolution_is_deterministic(scenarios: dict[str, ScenarioSpec]) -> None:
    spec = scenarios["partial_null_bug"]
    assert spec.resolve(seed=1) == spec.resolve(seed=1)


def test_seeds_vary_the_parameters(scenarios: dict[str, ScenarioSpec]) -> None:
    resolved = [scenarios["partial_null_bug"].resolve(seed) for seed in range(10)]
    assert len({(r.at_batch, r.params["column"], r.params["rate"]) for r in resolved}) > 1


def test_origin_is_the_injection_target(scenarios: dict[str, ScenarioSpec]) -> None:
    resolved = scenarios["duplicate_load"].resolve(seed=3)
    assert resolved.expected_origin == resolved.target
    assert resolved.target in {"raw.orders", "raw.payments"}


def test_clean_scenario_has_no_fault(scenarios: dict[str, ScenarioSpec]) -> None:
    resolved = scenarios["clean"].resolve(seed=1)
    assert (resolved.fault, resolved.expected_origin, resolved.expected_cause) == (
        None,
        None,
        "none",
    )


def test_unknown_fault_is_rejected() -> None:
    with pytest.raises(ValidationError, match="unknown fault"):
        ScenarioSpec.model_validate(
            {
                "id": "x",
                "description": "x",
                "at_batch": 30,
                "inject": {"fault": "explode", "target": "raw.orders"},
                "expected": {"cause": "unknown"},
            }
        )


def test_cause_none_requires_no_injection() -> None:
    with pytest.raises(ValidationError, match="cause 'none'"):
        ScenarioSpec.model_validate(
            {"id": "x", "description": "x", "at_batch": 30, "expected": {"cause": "unknown"}}
        )
