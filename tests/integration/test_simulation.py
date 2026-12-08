"""End-to-end simulation against PostgreSQL: each fault leaves its symptom in the data."""

from pathlib import Path
from typing import Any

import psycopg
import pytest

from dq_rca.generator.scenario import ResolvedScenario, load_scenarios
from dq_rca.generator.shop import REGIONS
from dq_rca.generator.simulation import SimulationResult, reset, simulate

pytestmark = pytest.mark.integration


def _run(conn: psycopg.Connection, repo_root: Path, scenario: str) -> SimulationResult:
    spec = load_scenarios(repo_root / "config" / "scenarios")[scenario]
    reset(conn, repo_root / "sql")
    return simulate(conn, spec.resolve(seed=1))


def _one(conn: psycopg.Connection, query: str, *params: Any) -> Any:
    row = conn.execute(query, params).fetchone()
    assert row is not None
    return row[0]


def _onset(result: SimulationResult) -> tuple[ResolvedScenario, str, str]:
    scenario = result.scenario
    return scenario, result.onset_batch_id, f"b{scenario.at_batch - 1:04d}"


def test_ground_truth_and_lineage(conn: psycopg.Connection, repo_root: Path) -> None:
    result = _run(conn, repo_root, "column_rename")

    truth = conn.execute(
        "SELECT batch_id, expected_origin, expected_cause, causal_change_id "
        "FROM sim.injected_faults"
    ).fetchall()
    assert truth == [
        (result.onset_batch_id, "raw.orders", "upstream_schema_change", result.causal_change_id)
    ]
    edges = conn.execute("SELECT upstream, downstream FROM meta.lineage_edges").fetchall()
    assert set(edges) == {
        ("src.orders_service", "raw.orders"),
        ("src.payments_api", "raw.payments"),
        ("raw.orders", "staging.orders_enriched"),
        ("raw.payments", "staging.orders_enriched"),
        ("staging.orders_enriched", "mart.daily_revenue"),
        ("staging.orders_enriched", "mart.customer_segments"),
    }


def test_column_rename(conn: psycopg.Connection, repo_root: Path) -> None:
    scenario, onset, before = _onset(_run(conn, repo_root, "column_rename"))
    new_column = scenario.params["to"]

    null_rate = "SELECT 1 - count(customer_id)::float / count(*) FROM {} WHERE batch_id = %s"
    assert _one(conn, null_rate.format("raw.orders"), onset) == 1.0
    assert _one(conn, null_rate.format("staging.orders_enriched"), onset) == 1.0
    assert _one(conn, f"SELECT count({new_column}) FROM raw.orders WHERE batch_id = %s", onset)
    schema_hashes = conn.execute(
        "SELECT r.batch_id, io.schema_hash FROM meta.pipeline_runs r "
        "JOIN meta.run_io io USING (run_id) "
        "WHERE io.dataset = 'raw.orders' AND io.direction = 'output' AND r.batch_id IN (%s, %s)",
        (before, onset),
    ).fetchall()
    assert len({schema_hash for _, schema_hash in schema_hashes}) == 2


def test_unit_change(conn: psycopg.Connection, repo_root: Path) -> None:
    _, onset, before = _onset(_run(conn, repo_root, "unit_change"))
    avg = "SELECT avg(amount) FROM raw.payments WHERE batch_id = %s"
    assert _one(conn, avg, onset) > 50 * _one(conn, avg, before)


def test_partner_feed_outage(conn: psycopg.Connection, repo_root: Path) -> None:
    scenario, onset, _ = _onset(_run(conn, repo_root, "partner_feed_outage"))
    down = list(REGIONS[scenario.params["region"]])
    query = "SELECT count(*) FROM raw.orders WHERE batch_id = %s AND country = ANY(%s)"
    assert _one(conn, query, onset, down) == 0
    paid_for_missing = (
        "SELECT count(*) FROM raw.payments p WHERE p.batch_id = %s AND NOT EXISTS "
        "(SELECT 1 FROM raw.orders o WHERE o.order_id = p.order_id)"
    )
    assert _one(conn, paid_for_missing, onset) > 0


def test_duplicate_load(conn: psycopg.Connection, repo_root: Path) -> None:
    scenario, onset, _ = _onset(_run(conn, repo_root, "duplicate_load"))
    key = {"raw.orders": "order_id", "raw.payments": "payment_id"}[scenario.target or ""]
    query = (
        f"SELECT count(*)::float / count(DISTINCT {key}) FROM {scenario.target} WHERE batch_id = %s"
    )
    assert _one(conn, query, onset) == 2.0
    runs = "SELECT count(*) FROM meta.pipeline_runs WHERE batch_id = %s AND job_name LIKE 'load_%%'"
    assert _one(conn, runs, onset) == 3


def test_late_arrival(conn: psycopg.Connection, repo_root: Path) -> None:
    scenario, onset, _ = _onset(_run(conn, repo_root, "late_arrival"))
    lag = (
        "SELECT extract(epoch FROM min(loaded_at) - min(created_at)) / 3600 FROM raw.orders "
        "WHERE batch_id = %s"
    )
    if scenario.target == "raw.payments":
        lag = lag.replace("created_at", "paid_at").replace("raw.orders", "raw.payments")
    assert _one(conn, lag, onset) > 2.0
    staged = "SELECT count(*) FROM staging.orders_enriched WHERE batch_id = %s"
    if scenario.target == "raw.orders":
        assert _one(conn, staged, onset) == 0
    else:
        paid = "SELECT count(paid_amount) FROM staging.orders_enriched WHERE batch_id = %s"
        assert _one(conn, staged, onset) > 0
        assert _one(conn, paid, onset) == 0


def test_partial_null_bug(conn: psycopg.Connection, repo_root: Path) -> None:
    scenario, onset, before = _onset(_run(conn, repo_root, "partial_null_bug"))
    column = scenario.params["column"]
    null_rate = (
        f"SELECT 1 - count({column})::float / count(*) FROM staging.orders_enriched "
        "WHERE batch_id = %s"
    )
    assert _one(conn, null_rate, onset) - _one(conn, null_rate, before) > 0.05
    version = (
        "SELECT job_version FROM meta.pipeline_runs "
        "WHERE job_name = 'build_orders_enriched' AND batch_id = %s"
    )
    causal = "SELECT version FROM meta.change_log WHERE change_id = %s"
    result_version = _one(conn, version, onset)
    assert result_version != _one(conn, version, before)
    truth = _one(conn, "SELECT causal_change_id FROM sim.injected_faults")
    assert result_version == _one(conn, causal, truth)


def test_clean_has_no_fault(conn: psycopg.Connection, repo_root: Path) -> None:
    _run(conn, repo_root, "clean")
    assert conn.execute(
        "SELECT fault, target_dataset, expected_cause FROM sim.injected_faults"
    ).fetchall() == [("none", None, "none")]
