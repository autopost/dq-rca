from datetime import timedelta

import pytest

from dq_rca.detection import DetectionConfig, learned_findings, missing_output_finding
from dq_rca.domain import CheckKind, ColumnSchema, RuleSource
from tests.factories import ORDERS_COLUMNS, history, make_profile

CONFIG = DetectionConfig()


def checks(
    profile_kwargs: dict[str, object], baseline_size: int = 20
) -> set[tuple[CheckKind, str | None]]:
    profile = make_profile(batch=baseline_size, **profile_kwargs)  # type: ignore[arg-type]
    return {(f.check, f.column) for f in learned_findings(profile, history(baseline_size), CONFIG)}


def test_normal_batch_has_no_findings() -> None:
    assert checks({}) == set()


def test_cold_start_runs_no_statistical_checks() -> None:
    assert checks({"row_count": 1200}, baseline_size=CONFIG.min_history - 1) == set()


def test_volume_spike() -> None:
    assert checks({"row_count": 1200}) == {(CheckKind.VOLUME, None)}


def test_null_rate_jump_on_a_column_that_is_never_null() -> None:
    # The baseline MAD is 0; the floor keeps the score finite and the check meaningful.
    profile = make_profile(batch=20, customer_null_rate=0.15)
    [finding] = learned_findings(profile, history(), CONFIG)
    assert (finding.check, finding.column) == (CheckKind.NULL_RATE, "customer_id")
    assert finding.rule_source is RuleSource.LEARNED
    assert finding.score == pytest.approx(0.15 / CONFIG.null_rate_floor)


def test_small_null_rate_change_is_tolerated() -> None:
    assert checks({"customer_null_rate": 0.01}) == set()


def test_unit_change_shifts_numeric_statistics() -> None:
    found = checks({"amount_p50": 6000.0})
    assert {(CheckKind.OUTLIER, "amount")} == found


def test_one_unit_change_of_an_integer_statistic_is_not_anomalous() -> None:
    assert checks({"items_p50": 3.0}) == set()
    assert (CheckKind.OUTLIER, "items") in checks({"items_p50": 9.0})


def test_categorical_mix_shift() -> None:
    shifted = {"US": 0.5, "DE": 0.5}
    assert checks({"countries": shifted}) == {(CheckKind.DISTRIBUTION, "country")}


def test_late_arrival() -> None:
    assert checks({"freshness_lag": timedelta(hours=3)}) == {(CheckKind.FRESHNESS, None)}


def test_schema_drift_names_the_change() -> None:
    renamed = [
        ColumnSchema(name="cust_id", data_type="text") if c.name == "customer_id" else c
        for c in ORDERS_COLUMNS
    ]
    profile = make_profile(batch=20, columns=renamed)
    [finding] = learned_findings(profile, history(), CONFIG)
    assert finding.check is CheckKind.SCHEMA_DRIFT
    assert "added cust_id" in finding.detail
    assert "removed customer_id" in finding.detail


def test_schema_drift_needs_only_one_previous_profile() -> None:
    profile = make_profile(batch=1, columns=ORDERS_COLUMNS[:-1])
    found = learned_findings(profile, history(1), CONFIG)
    assert [f.check for f in found] == [CheckKind.SCHEMA_DRIFT]


def test_missing_output_after_waiting_beyond_the_usual_lag() -> None:
    finding = missing_output_finding("raw.orders", "b0020", timedelta(hours=1), history(), CONFIG)
    assert finding is not None
    assert finding.check is CheckKind.FRESHNESS
    assert (
        missing_output_finding("raw.orders", "b0020", timedelta(minutes=2), history(), CONFIG)
        is None
    )
