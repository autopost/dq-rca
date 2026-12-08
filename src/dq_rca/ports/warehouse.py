from typing import Protocol

from dq_rca.domain import BatchRef, DatasetProfile, DatasetSpec


class WarehouseProfiler(Protocol):
    """Computes the statistical profile of one dataset batch inside the warehouse.

    Implementations issue aggregate queries only and never return row data (ADR-0012).
    One implementation per SQL dialect: Postgres here; Snowflake, BigQuery, Redshift
    are documented in docs/integration.md.
    """

    def profile(self, dataset: str, spec: DatasetSpec, batch: BatchRef) -> DatasetProfile: ...
