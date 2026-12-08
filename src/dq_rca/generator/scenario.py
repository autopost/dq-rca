"""Scenario specs: what to inject, when, with which change events and distractors.

Scenarios live in ``config/scenarios/*.yaml``. A spec may contain random values
(see ``params``); ``ScenarioSpec.resolve(seed)`` turns it into a concrete
``ResolvedScenario``. The expected origin is always the injection target: every fault
is injected where it happens (ADR-0016), so the target *is* the origin.
"""

from dataclasses import dataclass, field
from pathlib import Path
from random import Random
from typing import Any, Literal, Self

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator

from dq_rca.generator.faults import FAULTS
from dq_rca.generator.params import resolve

ChangeKind = Literal["deploy", "schema_migration", "config_change", "infra_change"]


class _Spec(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class ChangeSpec(_Spec):
    """A change event. ``{version}`` in the description is replaced by the new version."""

    kind: ChangeKind
    target: str
    description: str


class DistractorSpec(ChangeSpec):
    """A change event off the causal path, placed ``offset`` batches from the onset."""

    offset: int = 0


class InjectSpec(_Spec):
    fault: str
    target: Any
    """Dataset name, or a random spec such as ``{choice: [raw.orders, raw.payments]}``."""
    params: dict[str, Any] = Field(default_factory=dict)
    change_event: ChangeSpec | None = None


class ExpectedSpec(_Spec):
    cause: str


class ScenarioSpec(_Spec):
    id: str
    description: str
    at_batch: Any
    """Onset batch: where the fault starts, or the evaluation point for ``clean``."""
    tail_batches: int = Field(default=2, ge=0)
    """Batches generated after the onset; persistent faults stay active in them."""
    inject: InjectSpec | None = None
    distractors: list[DistractorSpec] = Field(default_factory=list)
    expected: ExpectedSpec

    @model_validator(mode="after")
    def _check_injection(self) -> Self:
        if self.inject is not None and self.inject.fault not in FAULTS:
            raise ValueError(f"unknown fault {self.inject.fault!r}; known: {sorted(FAULTS)}")
        if (self.inject is None) != (self.expected.cause == "none"):
            raise ValueError("only a scenario without injection may expect cause 'none'")
        return self

    def resolve(self, seed: int) -> "ResolvedScenario":
        rng = Random(f"{self.id}:{seed}:params")
        at_batch = int(resolve(self.at_batch, rng))
        target = str(resolve(self.inject.target, rng)) if self.inject else None
        params = resolve(self.inject.params, rng) if self.inject else {}
        return ResolvedScenario(
            scenario_id=self.id,
            seed=seed,
            at_batch=at_batch,
            total_batches=at_batch + 1 + self.tail_batches,
            fault=self.inject.fault if self.inject else None,
            target=target,
            params=params,
            change_event=self.inject.change_event if self.inject else None,
            distractors=list(self.distractors),
            expected_cause=self.expected.cause,
        )


@dataclass(frozen=True)
class ResolvedScenario:
    scenario_id: str
    seed: int
    at_batch: int
    total_batches: int
    fault: str | None
    target: str | None
    params: dict[str, Any]
    change_event: ChangeSpec | None
    distractors: list[DistractorSpec] = field(default_factory=list)
    expected_cause: str = "none"

    @property
    def expected_origin(self) -> str | None:
        return self.target


def load_scenario(path: Path) -> ScenarioSpec:
    return ScenarioSpec.model_validate(yaml.safe_load(path.read_text()))


def load_scenarios(directory: Path) -> dict[str, ScenarioSpec]:
    specs = (load_scenario(path) for path in sorted(directory.glob("*.yaml")))
    return {spec.id: spec for spec in specs}
