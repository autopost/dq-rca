from datetime import timedelta
from pathlib import Path

import pytest
from pydantic import ValidationError

from dq_rca.adapters.catalog.yaml_catalog import YamlCatalogSource
from dq_rca.domain import BatchSpec, ColumnContract, DatasetKind, DatasetSpec, Tier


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


def test_unknown_dataset_has_clear_error(repo_root: Path) -> None:
    catalog = YamlCatalogSource(repo_root / "config" / "catalog.yaml").load()
    with pytest.raises(KeyError, match="not declared"):
        catalog.spec("raw.nope")
