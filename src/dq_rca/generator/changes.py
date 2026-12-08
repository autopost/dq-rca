"""Change log: routine noise, the causal change and planted distractors (ADR-0016).

Routine changes happen across the whole run, so "a change happened near the anomaly" is
never evidence on its own. Distractors are planted close to the onset but off the causal
path. Routine noise on the causal target is suppressed around the onset, so the ground
truth stays unambiguous.

Deploy events also drive job versions: the runner records, for each run, the version of
the latest deploy of that job before the run started. The change log and the run events
are therefore consistent by construction.
"""

from bisect import bisect_right
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from random import Random

from dq_rca.generator.clock import SimClock
from dq_rca.generator.faults import ChangeTiming
from dq_rca.generator.scenario import ChangeSpec, ResolvedScenario

NOISE_RATE = 0.25
"""Probability of one routine change per batch window."""

QUIET_BEFORE_ONSET = 3
"""Batches before the onset in which routine changes to the causal target are suppressed."""

INITIAL_VERSIONS: dict[str, str] = {
    "src.orders_service": "2.2.0",
    "src.payments_api": "4.1.0",
}
DEFAULT_VERSION = "1.0.0"

AUTHORS: dict[str, str] = {
    "src.orders_service": "team-orders",
    "src.payments_api": "team-payments",
    "bi.revenue_dashboard": "team-finance-analytics",
    "warehouse": "team-infra",
    "scheduler": "team-infra",
}
DEFAULT_AUTHOR = "team-data-platform"

ROUTINE_CHANGES: tuple[ChangeSpec, ...] = tuple(
    ChangeSpec(kind=kind, target=target, description=description)
    for kind, target, description in (
        ("deploy", "src.orders_service", "Release {version}: dependency upgrades"),
        ("deploy", "src.orders_service", "Release {version}: checkout UI fixes"),
        ("deploy", "src.payments_api", "Release {version}: provider SDK update"),
        ("config_change", "src.payments_api", "Payment retry policy tuned"),
        ("deploy", "build_orders_enriched", "Release {version}: logging improvements"),
        ("deploy", "build_daily_revenue", "Release {version}: query formatting"),
        ("deploy", "build_customer_segments", "Release {version}: refactor CTEs"),
        ("config_change", "bi.revenue_dashboard", "Revenue dashboard layout updated"),
        ("infra_change", "warehouse", "PostgreSQL minor version patch applied"),
        ("config_change", "warehouse", "work_mem raised to 64MB"),
        ("infra_change", "scheduler", "Worker pool scaled out"),
    )
)


@dataclass(frozen=True)
class Change:
    change_id: str
    kind: str
    target: str
    version: str | None
    description: str
    author: str
    occurred_at: datetime


@dataclass(frozen=True)
class _Draft:
    occurred_at: datetime
    spec: ChangeSpec
    minor: bool
    causal: bool = False


class ChangeLog:
    def __init__(self, changes: Sequence[Change], causal_change_id: str | None) -> None:
        self.changes = list(changes)
        self.causal_change_id = causal_change_id
        self._deploys: dict[str, list[Change]] = {}
        for change in self.changes:
            if change.kind == "deploy":
                self._deploys.setdefault(change.target, []).append(change)

    def version_of(self, target: str, at: datetime) -> str:
        """Version of ``target`` at time ``at``: its latest deploy at or before ``at``."""
        deploys = self._deploys.get(target, [])
        index = bisect_right([d.occurred_at for d in deploys], at)
        if index == 0:
            return INITIAL_VERSIONS.get(target, DEFAULT_VERSION)
        version = deploys[index - 1].version
        assert version is not None
        return version


def build_change_log(
    scenario: ResolvedScenario, clock: SimClock, timing: ChangeTiming | None
) -> ChangeLog:
    rng = Random(f"changes:{scenario.scenario_id}:{scenario.seed}")
    onset = scenario.at_batch
    causal = scenario.change_event
    drafts: list[_Draft] = []

    for batch in range(scenario.total_batches):
        if rng.random() >= NOISE_RATE:
            continue
        spec = rng.choice(ROUTINE_CHANGES)
        offset = timedelta(minutes=rng.uniform(0, 60))
        if causal and spec.target == causal.target and batch >= onset - QUIET_BEFORE_ONSET:
            continue
        drafts.append(_Draft(clock.window_start(batch) + offset, spec, minor=False))

    if causal is not None:
        window_start = clock.window_start(onset)
        if timing == "within_window":
            # After the previous run of the affected job, before the faulty one.
            occurred_at = window_start + timedelta(minutes=rng.uniform(20, 70))
        else:
            occurred_at = window_start - timedelta(minutes=rng.uniform(5, 40))
        drafts.append(_Draft(occurred_at, causal, minor=True, causal=True))

    for distractor in scenario.distractors:
        window_start = clock.window_start(onset + distractor.offset)
        occurred_at = window_start + timedelta(minutes=rng.uniform(0, 50))
        drafts.append(_Draft(occurred_at, distractor, minor=True))

    return _assign_versions(sorted(drafts, key=lambda draft: draft.occurred_at))


def _assign_versions(drafts: Sequence[_Draft]) -> ChangeLog:
    versions = dict(INITIAL_VERSIONS)
    changes: list[Change] = []
    causal_change_id: str | None = None
    for number, draft in enumerate(drafts, start=1):
        spec = draft.spec
        version: str | None = None
        if spec.kind == "deploy":
            version = _bump(versions.get(spec.target, DEFAULT_VERSION), minor=draft.minor)
            versions[spec.target] = version
        change = Change(
            change_id=f"chg-{number:04d}",
            kind=spec.kind,
            target=spec.target,
            version=version,
            description=spec.description.format(version=version or ""),
            author=AUTHORS.get(spec.target, DEFAULT_AUTHOR),
            occurred_at=draft.occurred_at,
        )
        changes.append(change)
        if draft.causal:
            causal_change_id = change.change_id
    return ChangeLog(changes, causal_change_id)


def _bump(version: str, *, minor: bool) -> str:
    major, minor_part, patch = (int(part) for part in version.split("."))
    if minor:
        return f"{major}.{minor_part + 1}.0"
    return f"{major}.{minor_part}.{patch + 1}"
