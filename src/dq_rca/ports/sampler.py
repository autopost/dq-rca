from collections.abc import Sequence
from typing import Protocol

from pydantic import JsonValue

from dq_rca.domain import BatchRef, DatasetSpec


class RowSampler(Protocol):
    """A few rows of one batch, for the Diagnoser's ``sample_rows`` tool.

    The only row-level path to the LLM (ADR-0012): limited to a handful of rows and the
    requested columns, and never called for datasets tagged ``pii`` in the catalog.
    """

    def sample(
        self,
        dataset: str,
        spec: DatasetSpec,
        batch: BatchRef,
        columns: Sequence[str],
        limit: int,
    ) -> list[dict[str, JsonValue]]: ...
