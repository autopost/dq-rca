from datetime import timedelta
from pathlib import Path

import pytest
from pydantic import ValidationError

from dq_rca.adapters.catalog.yaml_catalog import YamlCatalogSource
from dq_rca.domain import (
    BatchSpec,
    Catalog,
    ColumnContract,
    DatasetDefaults,
    DatasetKind,
    DatasetSpec,
    Tier,
)


def test_most_critical_tier() -> None:
    assert Tier.most_critical([Tier.TIER_3, Tier.TIER_1, Tier.TIER_2]) is Tier.TIER_1


@pytest.mark.parametrize(
    ("raw", "expected"),
    [("90s", timedelta(seconds=90)), ("30m", timedelta(minutes=30)), ("2h", timedelta(hours=2))],
)
def test_compact_durations(raw: str, expected: timedelta) -> None:
    assert BatchSpec(time_column="loaded_at", grain=raw).grain == expected


def test_column_contract_accepts_yaml_aliases() -> None:
    contract = ColumnContract.model_validate({"type": "numeric", "min": 0, "max": 100})
    assert (contract.min_value, contract.max_value) == (0, 100)


def test_column_contract_rejects_inverted_range() -> None:
    with pytest.raises(ValidationError, match="greater than max"):
        ColumnContract.model_validate({"type": "numeric", "min": 10, "max": 1})


def test_source_cannot_declare_contract() -> None:
    with pytest.raises(ValidationError, match="source dataset"):
        DatasetSpec.model_validate(
            {"owner": "x", "tier": "tier-3", "kind": "source", "contract": {"columns": {}}}
        )


def test_unknown_fields_are_rejected() -> None:
    with pytest.raises(ValidationError):
        DatasetSpec.model_validate({"owner": "x", "tier": "tier-1", "tire": "typo"})


def test_repository_catalog_is_valid(repo_root: Path) -> None:
    catalog = YamlCatalogSource(repo_root / "config" / "catalog.yaml").load()

    assert catalog.spec("mart.daily_revenue").tier is Tier.TIER_1
    assert catalog.spec("src.orders_service").kind is DatasetKind.SOURCE
    assert "src.orders_service" not in set(catalog.tables())
    assert all(catalog.spec(name).contract is not None for name in catalog.tables())


def test_undeclared_dataset_gets_defaults() -> None:
    catalog = Catalog()
    spec = catalog.spec("raw.undeclared")

    assert not catalog.is_declared("raw.undeclared")
    assert (spec.owner, spec.tier, spec.contract) == ("unassigned", Tier.TIER_3, None)
    assert spec.batch == BatchSpec(time_column="loaded_at", grain="1h")


def test_defaults_are_configurable() -> None:
    catalog = Catalog.model_validate(
        {"defaults": {"owner": "team-data-platform", "tier": "tier-2", "batch": None}}
    )
    spec = catalog.spec("raw.undeclared")

    assert (spec.owner, spec.tier, spec.batch) == ("team-data-platform", Tier.TIER_2, None)


def test_declared_spec_wins_over_defaults() -> None:
    declared = DatasetSpec(owner="team-finance", tier=Tier.TIER_1)
    catalog = Catalog(defaults=DatasetDefaults(), datasets={"mart.x": declared})

    assert catalog.spec("mart.x") is declared
