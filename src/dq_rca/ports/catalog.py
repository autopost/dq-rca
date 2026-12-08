from typing import Protocol

from dq_rca.domain import Catalog


class CatalogSource(Protocol):
    """Declared metadata: owners, tiers, data contracts.

    Implementations: YAML in the repository (demo); DataHub, OpenMetadata, Glue Data
    Catalog, dbt ``schema.yml`` (documented).
    """

    def load(self) -> Catalog: ...
