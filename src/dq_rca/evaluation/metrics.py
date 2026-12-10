"""Eval metrics and the results table (docs/evaluation.md, section 3.4).

Correctness is categorical (cause enum, dataset id, change id); no free text is
judged. Counts are reported as fractions, not percentages: with three seeds per
scenario a percentage claims more precision than the data has.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from statistics import mean

from dq_rca.domain import IntegrationLevel
from dq_rca.evaluation.experiment import EvalConfig, IncidentOutcome, RunOutcome


@dataclass(frozen=True)
class Fraction:
    hits: int
    total: int

    def __str__(self) -> str:
        return f"{self.hits}/{self.total}" if self.total else "n/a"


def fraction(flags: Sequence[bool]) -> Fraction:
    return Fraction(sum(flags), len(flags))


@dataclass(frozen=True)
class ConfigSummary:
    config: str
    runs: int
    incidents_per_fault: float
    origin_accuracy: Fraction
    rca_top1: Fraction
    rca_top3: Fraction
    attribution: Fraction | None
    grounded_without_retry: Fraction
    well_formed_first_try: Fraction
    confidence_gap: float | None
    hitl_rate: Fraction
    plan_valid_first_try: Fraction
    plan_complete: Fraction
    plan_targets_origin: Fraction
    false_alarms: int
    calls_per_incident: float
    tokens_per_incident: float
    seconds_per_incident: float
    cost: float


def summarize(outcomes: Sequence[RunOutcome], config: str) -> ConfigSummary:
    runs = [o for o in outcomes if o.config == config]
    faulty = [r for r in runs if r.truth.fault is not None]
    incidents = [i for r in runs for i in r.incidents]
    after_onset = [(r, i) for r in faulty for i in r.incidents if i.after_onset]
    primaries = [(r, r.primary) for r in faulty]
    scored = [(r, p) for r, p in primaries if p is not None]
    with_change = [(r, p) for r, p in primaries if r.truth.causal_change is not None]
    planned = [i for i in incidents if i.plan_phases]
    level = EvalConfig.parse(config).level

    def correct(run: RunOutcome, primary: IncidentOutcome | None, top: int) -> bool:
        return primary is not None and run.truth.cause in primary.causes[:top]

    right = [p.confidence for r, p in scored if correct(r, p, 1) and p.confidence is not None]
    wrong = [p.confidence for r, p in scored if not correct(r, p, 1) and p.confidence is not None]
    return ConfigSummary(
        config=config,
        runs=len(runs),
        incidents_per_fault=_mean([sum(i.after_onset for i in r.incidents) for r in faulty]),
        origin_accuracy=fraction([i.origin == r.truth.origin for r, i in after_onset]),
        rca_top1=fraction([correct(r, p, 1) for r, p in primaries]),
        rca_top3=fraction([correct(r, p, 3) for r, p in primaries]),
        attribution=(
            fraction(
                [
                    p is not None and f"change:{r.truth.causal_change}" in p.cited
                    for r, p in with_change
                ]
            )
            if level in (IntegrationLevel.L2, IntegrationLevel.L3)
            else None
        ),
        grounded_without_retry=fraction([i.grounding_failures == 0 for i in incidents]),
        well_formed_first_try=fraction([i.format_failures == 0 for i in incidents]),
        confidence_gap=mean(right) - mean(wrong) if right and wrong else None,
        hitl_rate=fraction([i.context_requests > 0 for i in incidents]),
        plan_valid_first_try=fraction([i.plan_failures == 0 for i in planned]),
        plan_complete=fraction([len(i.plan_phases) == 3 for i in planned]),
        plan_targets_origin=fraction([i.origin in i.plan_targets for i in planned]),
        false_alarms=sum(len(r.incidents) for r in runs if r.truth.fault is None)
        + sum(not i.after_onset for r in faulty for i in r.incidents),
        calls_per_incident=_mean([i.calls for i in incidents]),
        tokens_per_incident=_mean([i.input_tokens + i.output_tokens for i in incidents]),
        seconds_per_incident=_mean([i.seconds for i in incidents]),
        cost=sum(i.cost for i in incidents),
    )


def by_scenario(outcomes: Sequence[RunOutcome], configs: Sequence[str]) -> list[list[str]]:
    """RCA top-1 per scenario and configuration."""
    scenarios = sorted({o.scenario for o in outcomes if o.truth.fault is not None})
    rows = []
    for scenario in scenarios:
        row = [scenario]
        for config in configs:
            runs = [o for o in outcomes if o.scenario == scenario and o.config == config]
            row.append(
                str(
                    fraction(
                        [
                            r.primary is not None and r.truth.cause in r.primary.causes[:1]
                            for r in runs
                        ]
                    )
                )
            )
        rows.append(row)
    return rows


def markdown(outcomes: Sequence[RunOutcome], configs: Sequence[str], header: str) -> str:
    summaries = [summarize(outcomes, c) for c in configs if any(o.config == c for o in outcomes)]
    names = [s.config for s in summaries]
    lines = [header, "", "### Diagnosis", ""]
    lines += _table(
        [
            "Config",
            "Inc/fault",
            "Origin acc",
            "RCA top-1",
            "RCA top-3",
            "Attribution",
            "Grounded w/o retry",
            "Well-formed 1st try",
            "Conf. gap",
            "HITL rate",
        ],
        [
            [
                s.config,
                f"{s.incidents_per_fault:.1f}",
                str(s.origin_accuracy),
                str(s.rca_top1),
                str(s.rca_top3),
                str(s.attribution) if s.attribution else "n/a",
                str(s.grounded_without_retry),
                str(s.well_formed_first_try),
                f"{s.confidence_gap:+.2f}" if s.confidence_gap is not None else "n/a",
                str(s.hitl_rate),
            ]
            for s in summaries
        ],
    )
    lines += ["", "### Remediation and cost", ""]
    lines += _table(
        [
            "Config",
            "Plan valid 1st try",
            "Plan complete",
            "Targets origin",
            "False alarms",
            "LLM calls/inc",
            "Tokens/inc",
            "Seconds/inc",
            "Cost",
        ],
        [
            [
                s.config,
                str(s.plan_valid_first_try),
                str(s.plan_complete),
                str(s.plan_targets_origin),
                str(s.false_alarms),
                f"{s.calls_per_incident:.1f}",
                f"{s.tokens_per_incident:,.0f}",
                f"{s.seconds_per_incident:.0f}",
                f"${s.cost:.3f}",
            ]
            for s in summaries
        ],
    )
    lines += ["", "### RCA top-1 by scenario", ""]
    lines += _table(["Scenario", *names], by_scenario(outcomes, names))
    return "\n".join(lines) + "\n"


def _table(header: list[str], rows: list[list[str]]) -> list[str]:
    return [
        "| " + " | ".join(header) + " |",
        "|" + "---|" * len(header),
        *["| " + " | ".join(row) + " |" for row in rows],
    ]


def _mean(values: Sequence[float]) -> float:
    return mean(values) if values else 0.0
