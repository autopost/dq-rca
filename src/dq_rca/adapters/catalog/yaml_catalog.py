from pathlib import Path

import yaml

from dq_rca.domain import Catalog


class YamlCatalogSource:
    """Loads declared metadata from a YAML file versioned with the code.

    Data contracts as code: changes to owners, tiers and contracts go through review
    like any other change.
    """

    def __init__(self, path: Path) -> None:
        self._path = path

    def load(self) -> Catalog:
        with self._path.open(encoding="utf-8") as file:
            return Catalog.model_validate(yaml.safe_load(file))
