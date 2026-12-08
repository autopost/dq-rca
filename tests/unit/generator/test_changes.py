from pathlib import Path

import pytest

from dq_rca.generator.changes import INITIAL_VERSIONS, QUIET_BEFORE_ONSET, build_change_log
from dq_rca.generator.clock import SimClock
from dq_rca.generator.jobs import TRANSFORM_JOBS
from dq_rca.generator.scenario import ResolvedScenario, load_scenarios


@pytest.fixture
def column_rename(repo_root: Path) -> ResolvedScenario:
    return load_scenarios(repo_root / "config" / "scenarios")["column_rename"].resolve(seed=1)


def test_causal_change_lands_just_before_the_faulty_window(
    column_rename: ResolvedScenario,
) -> None:
    clock = SimClock()
    log = build_change_log(column_rename, clock, "before_window")
    causal = next(c for c in log.changes if c.change_id == log.causal_change_id)

    assert causal.target == "src.orders_service"
    assert causal.version is not None
    assert causal.version.endswith(".0")
    assert clock.window_start(column_rename.at_batch - 1) < causal.occurred_at
    assert causal.occurred_at < clock.window_start(column_rename.at_batch)


def test_causal_job_release_lands_between_two_runs_of_the_job(
    column_rename: ResolvedScenario,
) -> None:
    clock = SimClock()
    log = build_change_log(column_rename, clock, "within_window")
    causal = next(c for c in log.changes if c.change_id == log.causal_change_id)

    staging_offset = next(j.offset for j in TRANSFORM_JOBS if j.name == "build_orders_enriched")
    previous_run = clock.window_end(column_rename.at_batch - 1) + staging_offset
    faulty_run = clock.window_end(column_rename.at_batch) + staging_offset
    assert previous_run < causal.occurred_at < faulty_run


@pytest.mark.parametrize("seed", range(20))
def test_no_routine_change_to_the_causal_target_near_the_onset(repo_root: Path, seed: int) -> None:
    scenario = load_scenarios(repo_root / "config" / "scenarios")["column_rename"].resolve(seed)
    clock = SimClock()
    log = build_change_log(scenario, clock, "before_window")
    quiet_from = clock.window_start(scenario.at_batch - QUIET_BEFORE_ONSET)

    near = [
        c for c in log.changes if c.target == "src.orders_service" and c.occurred_at >= quiet_from
    ]
    assert [c.change_id for c in near] == [log.causal_change_id]


def test_distractors_are_planted(column_rename: ResolvedScenario) -> None:
    log = build_change_log(column_rename, SimClock(), "before_window")
    descriptions = {c.description for c in log.changes}
    assert "Revenue dashboard filters reworked" in descriptions


def test_version_of_follows_deploys(column_rename: ResolvedScenario) -> None:
    log = build_change_log(column_rename, SimClock(), "before_window")
    causal = next(c for c in log.changes if c.change_id == log.causal_change_id)

    before = log.version_of("src.orders_service", causal.occurred_at - SimClock().grain * 40)
    assert before == INITIAL_VERSIONS["src.orders_service"]
    assert log.version_of("src.orders_service", causal.occurred_at) == causal.version
