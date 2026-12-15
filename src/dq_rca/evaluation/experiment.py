"""Evaluation runs: scenarios x seeds x configurations against ground truth (ADR-0005).

One lockstep run per scenario, seed and integration level. Every configuration at that
level (K=0, K=5) investigates each incident when it opens, with its own model, tracker
and checkpointer, so configurations see the same incidents at the same moment.

Humans are replaced by an auto-responder that never uses ground truth: context
requests get "no additional information", plans are approved (docs/evaluation.md 3.5).

Results are appended to ``runs.jsonl`` one line per (scenario, seed, configuration),
so an interrupted or budget-stopped eval keeps what it finished and can resume.
"""

import json
import time
from collections.abc import Callable, Iterable, Sequence
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from langchain_core.callbacks import BaseCallbackHandler
from langchain_core.language_models import BaseChatModel
from langgraph.checkpoint.memory import InMemorySaver
from psycopg import Connection

from dq_rca.adapters.changes.native import NativeChangeEventSource
from dq_rca.adapters.checkpoint import checkpoint_serializer
from dq_rca.adapters.human.console import RecordingHumanGate
from dq_rca.adapters.llm import Usage, UsageTracker
from dq_rca.adapters.llm.replay import Recording, ResponseRecorder
from dq_rca.adapters.sinks.markdown import ListSink
from dq_rca.adapters.store.postgres import PostgresStateStore
from dq_rca.adapters.warehouse.postgres import PostgresRowSampler, PostgresSqlValidator
from dq_rca.agents.prefetch import PrefetchSources
from dq_rca.domain import (
    ActionKind,
    Catalog,
    HumanRequest,
    HumanRequestKind,
    HumanResponse,
    Incident,
    IncidentReport,
    IntegrationLevel,
    RemediationPhase,
)
from dq_rca.evaluation.lockstep import run_detection
from dq_rca.generator.scenario import ScenarioSpec
from dq_rca.graph.incident import AgentConfig, IncidentGraphDeps, thread_id
from dq_rca.graph.investigator import Investigator
from dq_rca.ports import Clock

NO_CONTEXT = "No additional information is available."
MAX_RESUMES = 6


@dataclass(frozen=True)
class EvalConfig:
    level: IntegrationLevel
    tool_budget: int

    @property
    def name(self) -> str:
        return f"{self.level.value}/K{self.tool_budget}"

    @classmethod
    def parse(cls, name: str) -> "EvalConfig":
        level, _, budget = name.partition("/K")
        return cls(IntegrationLevel(level), int(budget))


CONFIGS: tuple[EvalConfig, ...] = tuple(
    EvalConfig.parse(name) for name in ("L0/K0", "L0/K5", "L1/K5", "L2/K0", "L2/K5")
)


@dataclass(frozen=True)
class GroundTruth:
    fault: str | None
    origin: str | None
    cause: str
    causal_change: str | None


@dataclass
class IncidentOutcome:
    incident_id: str
    origin: str
    opened_at: str
    after_onset: bool
    status: str
    revision: int = 0
    """One outcome per investigation: a revised incident appears once per revision."""
    causes: list[str] = field(default_factory=list)
    """Hypothesis causes, ranked."""
    confidence: float | None = None
    cited: list[str] = field(default_factory=list)
    """Evidence cited by the primary hypothesis."""
    grounding_failures: int = 0
    """Diagnoses citing evidence that does not exist (hallucination proxy)."""
    format_failures: int = 0
    """Diagnoses missing or breaking the submission contract."""
    diagnosis_rejections: list[str] = field(default_factory=list)
    """Why each rejected diagnosis was rejected, as the critique told the model."""
    context_requests: int = 0
    approval_requests: int = 0
    plan_phases: list[str] = field(default_factory=list)
    plan_targets: list[str] = field(default_factory=list)
    sql_actions: int = 0
    plan_failures: int = 0
    plan_rejections: list[str] = field(default_factory=list)
    """Why each rejected plan was rejected, as the critique told the model."""
    calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cost: float = 0.0
    seconds: float = 0.0


@dataclass
class RunOutcome:
    config: str
    scenario: str
    seed: int
    model: str
    truth: GroundTruth
    detected: bool
    false_alarms: int
    incidents: list[IncidentOutcome]

    @property
    def key(self) -> tuple[str, int, str]:
        return (self.scenario, self.seed, self.config)

    @property
    def latest(self) -> list[IncidentOutcome]:
        """One outcome per incident: its last revision, in the order incidents opened."""
        last = {i.incident_id: i for i in self.incidents}
        return [last[incident_id] for incident_id in dict.fromkeys(last)]

    @property
    def primary(self) -> IncidentOutcome | None:
        """The incident scored for diagnosis: the first one at the expected origin, as of
        its last revision (the report a human ends up with)."""
        for incident in self.latest:
            if incident.after_onset and incident.origin == self.truth.origin:
                return incident
        return None

    def to_json(self) -> str:
        return json.dumps(asdict(self), sort_keys=True)

    @classmethod
    def from_json(cls, line: str) -> "RunOutcome":
        data = json.loads(line)
        data["truth"] = GroundTruth(**data["truth"])
        data["incidents"] = [IncidentOutcome(**i) for i in data["incidents"]]
        return cls(**data)


class BudgetExceeded(Exception):
    pass


ModelFactory = Callable[[Sequence[BaseCallbackHandler]], BaseChatModel]
"""Builds the chat model for one configuration, with the eval's callbacks attached."""


@dataclass
class Budget:
    limit: float
    spent: float = 0.0

    def check(self) -> None:
        if self.spent >= self.limit:
            raise BudgetExceeded(f"budget of ${self.limit:.2f} reached (${self.spent:.4f})")


def investigate_unattended(
    investigator: Investigator, incident: Incident
) -> tuple[IncidentReport | None, list[HumanRequest]]:
    """Run one incident, answering every human request without ground truth."""
    requests: list[HumanRequest] = []
    thread = thread_id(incident)
    report = investigator(incident)
    for _ in range(MAX_RESUMES):
        if report is not None:
            break
        waiting = investigator.waiting(thread)
        if not waiting:
            break
        request = HumanRequest.model_validate(waiting[0])
        requests.append(request)
        if request.kind is HumanRequestKind.CONTEXT:
            response = HumanResponse(
                incident_id=incident.incident_id, kind=request.kind, answer=NO_CONTEXT
            )
        else:
            response = HumanResponse(
                incident_id=incident.incident_id,
                kind=request.kind,
                approved=True,
                answer="auto-approved (evaluation)",
            )
        report = investigator.resume(response, thread)
    return report, requests


class _ConfigRunner:
    """One configuration's model, usage and recording, reused across runs."""

    def __init__(self, config: EvalConfig, model_factory: ModelFactory, model_name: str) -> None:
        self.config = config
        self.model_name = model_name
        self.tracker = UsageTracker()
        self.recorder = ResponseRecorder()
        self.model = model_factory([self.tracker, self.recorder])
        self.outcomes: list[IncidentOutcome] = []
        self.recorded: dict[str, list[Any]] = {}

    def start_run(self) -> None:
        self.outcomes, self.recorded = [], {}

    def cost(self) -> float:
        return self.tracker.usage.cost(self.model_name)


def run_eval(
    conn: Connection,
    specs: Iterable[ScenarioSpec],
    seeds: Sequence[int],
    configs: Sequence[EvalConfig],
    *,
    catalog: Catalog,
    sql_dir: Path,
    model_factory: ModelFactory,
    model_name: str,
    budget: Budget,
    results: Path,
    recordings: Path | None = None,
    record: Sequence[str] = (),
    commit: str = "unknown",
    today: str = "",
    progress: Callable[[str], None] = lambda _: None,
) -> list[RunOutcome]:
    """Run what is missing from ``results`` (a ``runs.jsonl``); return every outcome."""
    outcomes = load_outcomes(results)
    done = {o.key for o in outcomes}
    runners = {c.name: _ConfigRunner(c, model_factory, model_name) for c in configs}
    levels = sorted({c.level for c in configs})
    results.parent.mkdir(parents=True, exist_ok=True)

    for spec in specs:
        for seed in seeds:
            for level in levels:
                pending = [
                    runners[c.name]
                    for c in configs
                    if c.level is level and (spec.id, seed, c.name) not in done
                ]
                if not pending:
                    continue
                for runner in pending:
                    runner.start_run()
                started = time.monotonic()
                run = run_detection(
                    conn,
                    spec,
                    seed,
                    level,
                    catalog=catalog,
                    sql_dir=sql_dir,
                    investigator=_investigator_factory(conn, catalog, pending, budget),
                )
                truth = ground_truth(conn, spec.id, seed)
                for runner in pending:
                    outcome = RunOutcome(
                        config=runner.config.name,
                        scenario=spec.id,
                        seed=seed,
                        model=model_name,
                        truth=truth,
                        detected=run.detected,
                        false_alarms=len(run.false_alarms),
                        incidents=_mark_onset(runner.outcomes, run.onset_at),
                    )
                    with results.open("a") as file:
                        file.write(outcome.to_json() + "\n")
                    outcomes.append(outcome)
                    if recordings is not None and runner.config.name in record:
                        Recording(
                            model=model_name,
                            recorded_at=today,
                            commit=commit,
                            incidents=runner.recorded,
                        ).save(recordings / recording_name(spec.id, seed, runner.config))
                progress(
                    f"{spec.id:<20} seed {seed}  {level.value}  "
                    f"incidents {len(run.incidents)}  {time.monotonic() - started:5.0f}s  "
                    f"spent ${budget.spent:.4f}"
                )
    return outcomes


def recording_name(scenario: str, seed: int, config: EvalConfig) -> str:
    return f"{scenario}-s{seed}-{config.level.value}-K{config.tool_budget}.json"


def load_outcomes(results: Path) -> list[RunOutcome]:
    if not results.exists():
        return []
    return [RunOutcome.from_json(line) for line in results.read_text().splitlines() if line]


def ground_truth(conn: Connection, scenario_id: str, seed: int) -> GroundTruth:
    """Read by the harness only, after the run; DQ-RCA never reads ``sim``."""
    row = conn.execute(
        "SELECT fault, expected_origin, expected_cause, causal_change_id "
        "FROM sim.injected_faults WHERE scenario_id = %s AND seed = %s",
        (scenario_id, seed),
    ).fetchone()
    assert row is not None, f"no ground truth for {scenario_id} seed {seed}"
    fault, origin, cause, change = row
    return GroundTruth(
        fault=None if fault == "none" else fault, origin=origin, cause=cause, causal_change=change
    )


def _investigator_factory(
    conn: Connection, catalog: Catalog, runners: Sequence[_ConfigRunner], budget: Budget
) -> Callable[[Clock], Callable[[Incident], object]]:
    def factory(clock: Clock) -> Callable[[Incident], object]:
        investigators = [
            (
                runner,
                Investigator(
                    IncidentGraphDeps(
                        model=runner.model,
                        sources=PrefetchSources(
                            store=PostgresStateStore(conn),
                            catalog=catalog,
                            clock=clock,
                            changes=NativeChangeEventSource(conn),
                        ),
                        gate=RecordingHumanGate(),
                        sink=ListSink(),
                        sampler=PostgresRowSampler(conn),
                        validator=PostgresSqlValidator(conn),
                        config=AgentConfig(tool_budget=runner.config.tool_budget),
                    ),
                    InMemorySaver(serde=checkpoint_serializer()),
                ),
            )
            for runner in runners
        ]

        def investigate(incident: Incident) -> None:
            for runner, investigator in investigators:
                budget.check()
                before = Usage(**asdict(runner.tracker.usage))
                cost_before = runner.cost()
                started = time.monotonic()
                report, requests = investigate_unattended(investigator, incident)
                outcome = _outcome(
                    incident, report, requests, investigator.state(thread_id(incident))
                )
                after = runner.tracker.usage
                outcome.opened_at = clock.now().isoformat()
                outcome.seconds = round(time.monotonic() - started, 1)
                outcome.calls = after.calls - before.calls
                outcome.input_tokens = after.input_tokens - before.input_tokens
                outcome.output_tokens = after.output_tokens - before.output_tokens
                outcome.cost = round(runner.cost() - cost_before, 6)
                budget.spent += outcome.cost
                runner.outcomes.append(outcome)
                runner.recorded[incident.incident_id] = runner.recorder.take()

        return investigate

    return factory


def _outcome(
    incident: Incident,
    report: IncidentReport | None,
    requests: list[HumanRequest],
    state: dict[str, Any],
) -> IncidentOutcome:
    outcome = IncidentOutcome(
        incident_id=incident.incident_id,
        origin=incident.origin_dataset,
        opened_at="",
        after_onset=False,
        status=report.status.value if report else "unfinished",
        revision=incident.revision,
        grounding_failures=state.get("grounding_failures", 0),
        format_failures=state.get("format_failures", 0),
        plan_failures=state.get("plan_failures", 0),
        diagnosis_rejections=state.get("diagnosis_rejections", []),
        plan_rejections=state.get("plan_rejections", []),
        context_requests=sum(r.kind is HumanRequestKind.CONTEXT for r in requests),
        approval_requests=sum(r.kind is HumanRequestKind.APPROVAL for r in requests),
    )
    if report is not None and report.diagnosis is not None:
        outcome.causes = [h.cause.value for h in report.diagnosis.hypotheses]
        outcome.confidence = report.diagnosis.primary.confidence
        outcome.cited = sorted(report.diagnosis.primary.supporting_evidence)
    if report is not None and report.plan is not None:
        plan = report.plan
        outcome.plan_phases = [p.value for p in RemediationPhase if plan.actions_in(p)]
        outcome.plan_targets = sorted({a.target_dataset for a in plan.actions if a.target_dataset})
        outcome.sql_actions = sum(
            a.kind in (ActionKind.SQL, ActionKind.BACKFILL) for a in plan.actions
        )
    return outcome


def _mark_onset(outcomes: list[IncidentOutcome], onset: datetime) -> list[IncidentOutcome]:
    """The onset is known once the run is over; incidents before it are false alarms."""
    for outcome in outcomes:
        outcome.after_onset = datetime.fromisoformat(outcome.opened_at) >= onset
    return outcomes
