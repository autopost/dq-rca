"""Detection and classification end to end, in lockstep with the simulated pipeline."""

from pathlib import Path

import psycopg
import pytest

from dq_rca.adapters.catalog.yaml_catalog import YamlCatalogSource
from dq_rca.domain import CheckKind, IntegrationLevel, Severity
from dq_rca.evaluation.lockstep import DetectionRun, run_detection
from dq_rca.generator.scenario import load_scenarios

pytestmark = pytest.mark.integration

EXPECTED_TYPES = {
    "column_rename": {CheckKind.SCHEMA_DRIFT},
    # x100 amounts may or may not cross the declared maximum, depending on the seed.
    "unit_change": {CheckKind.RANGE, CheckKind.OUTLIER},
    "partner_feed_outage": {CheckKind.VOLUME},
    "duplicate_load": {CheckKind.VOLUME},
    "late_arrival": {CheckKind.FRESHNESS},
    "partial_null_bug": {CheckKind.NULL_RATE},
}


def _detect(
    conn: psycopg.Connection, repo_root: Path, scenario: str, level: IntegrationLevel
) -> DetectionRun:
    spec = load_scenarios(repo_root / "config" / "scenarios")[scenario]
    catalog = YamlCatalogSource(repo_root / "config" / "catalog.yaml").load()
    return run_detection(conn, spec, 1, level, catalog=catalog, sql_dir=repo_root / "sql")


@pytest.mark.parametrize("scenario", sorted(EXPECTED_TYPES))
def test_l1_finds_the_injected_origin_once(
    conn: psycopg.Connection, repo_root: Path, scenario: str
) -> None:
    run = _detect(conn, repo_root, scenario, IntegrationLevel.L1)

    assert run.false_alarms == []
    [detection] = run.detections
    assert detection.incident.batch_id == f"b{run.scenario.at_batch:04d}"
    assert detection.incident.anomaly_type in EXPECTED_TYPES[scenario]


def test_l1_clean_run_raises_nothing(conn: psycopg.Connection, repo_root: Path) -> None:
    assert _detect(conn, repo_root, "clean", IntegrationLevel.L1).incidents == []


def test_l1_rename_is_sev1_and_persists_as_one_incident(
    conn: psycopg.Connection, repo_root: Path
) -> None:
    run = _detect(conn, repo_root, "column_rename", IntegrationLevel.L1)
    [opened] = run.incidents
    assert opened.incident.severity is Severity.SEV1
    ongoing = conn.execute("SELECT incident -> 'ongoing_batches' FROM dq.incidents").fetchone()
    assert ongoing is not None
    assert len(ongoing[0]) == run.scenario.total_batches - run.scenario.at_batch - 1


def test_l0_detects_without_lineage_but_cannot_correlate(
    conn: psycopg.Connection, repo_root: Path
) -> None:
    run = _detect(conn, repo_root, "column_rename", IntegrationLevel.L0)

    assert run.detected
    assert run.false_alarms == []
    origins = {i.incident.origin_dataset for i in run.incidents}
    assert {"raw.orders", "staging.orders_enriched"} <= origins
    assert all(i.incident.blast_radius == [] for i in run.incidents)
