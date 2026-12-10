from dq_rca.evaluation.experiment import GroundTruth, IncidentOutcome, RunOutcome
from dq_rca.evaluation.metrics import Fraction, markdown, summarize

RENAME = GroundTruth(
    fault="rename_column",
    origin="raw.orders",
    cause="upstream_schema_change",
    causal_change="chg-0009",
)
CLEAN = GroundTruth(fault=None, origin=None, cause="none", causal_change=None)


def incident(origin: str = "raw.orders", *causes: str, **fields: object) -> IncidentOutcome:
    values: dict[str, object] = {
        "incident_id": f"inc:{origin}",
        "origin": origin,
        "opened_at": "2026-03-03T09:05:00+00:00",
        "after_onset": True,
        "status": "proposed",
        "causes": list(causes),
        "confidence": 0.9,
        "plan_phases": ["containment", "correction", "prevention"],
        "plan_targets": [origin],
        "calls": 4,
        "input_tokens": 1000,
        "output_tokens": 200,
        "cost": 0.002,
    }
    return IncidentOutcome(**{**values, **fields})  # type: ignore[arg-type]


def run(config: str, truth: GroundTruth, *incidents: IncidentOutcome, seed: int = 1) -> RunOutcome:
    return RunOutcome(
        config=config,
        scenario="column_rename" if truth.fault else "clean",
        seed=seed,
        model="m",
        truth=truth,
        detected=bool(incidents),
        false_alarms=0,
        incidents=list(incidents),
    )


def test_rca_is_scored_on_the_first_incident_at_the_true_origin() -> None:
    outcomes = [
        run(
            "L0/K5",
            RENAME,
            incident("staging.orders_enriched", "transformation_bug"),
            incident("raw.orders", "upstream_schema_change"),
        ),
        run(
            "L0/K5",
            RENAME,
            incident("raw.orders", "semantic_change", "upstream_schema_change"),
            seed=2,
        ),
    ]
    summary = summarize(outcomes, "L0/K5")

    assert summary.rca_top1 == Fraction(1, 2)
    assert summary.rca_top3 == Fraction(2, 2)
    assert summary.origin_accuracy == Fraction(2, 3)
    assert summary.incidents_per_fault == 1.5
    assert summary.attribution is None  # no change events at L0


def test_attribution_needs_the_causal_change_cited() -> None:
    cited = incident("raw.orders", "upstream_schema_change", cited=["change:chg-0009"])
    uncited = incident("raw.orders", "upstream_schema_change", cited=["change:chg-0007"])
    summary = summarize(
        [run("L2/K5", RENAME, cited), run("L2/K5", RENAME, uncited, seed=2)], "L2/K5"
    )
    assert summary.attribution == Fraction(1, 2)


def test_missed_fault_counts_as_wrong_and_clean_incidents_as_false_alarms() -> None:
    outcomes = [
        run("L1/K5", RENAME),
        run("L1/K5", CLEAN, incident("raw.payments", "unknown")),
        run(
            "L1/K5",
            RENAME,
            incident("raw.orders", "upstream_schema_change", after_onset=False),
            seed=2,
        ),
    ]
    summary = summarize(outcomes, "L1/K5")
    assert summary.rca_top1 == Fraction(0, 2)
    assert summary.false_alarms == 2


def test_confidence_gap_and_markdown() -> None:
    outcomes = [
        run("L2/K0", RENAME, incident("raw.orders", "upstream_schema_change", confidence=0.9)),
        run("L2/K0", RENAME, incident("raw.orders", "unknown", confidence=0.4), seed=2),
    ]
    summary = summarize(outcomes, "L2/K0")
    assert summary.confidence_gap is not None
    assert round(summary.confidence_gap, 2) == 0.5

    text = markdown(outcomes, ["L2/K0", "L2/K5"], "header")
    assert "| L2/K0 | 1.0 | 2/2 | 1/2 |" in text
    assert "L2/K5" not in text  # configurations without runs are left out
    assert "| column_rename | 1/2 |" in text


def test_a_revised_incident_is_scored_on_its_last_revision_and_counted_once() -> None:
    opened = incident("raw.orders", "upstream_outage")
    revised = incident("raw.orders", "upstream_delay", revision=1)
    late = GroundTruth(
        fault="delay_load", origin="raw.orders", cause="upstream_delay", causal_change=None
    )
    summary = summarize([run("L1/K5", late, opened, revised)], "L1/K5")

    assert summary.rca_top1 == Fraction(1, 1)
    assert summary.incidents_per_fault == 1.0
    assert summary.cost == 2 * 0.002  # both investigations were paid for
