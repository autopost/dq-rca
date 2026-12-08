"""Pipeline runs: the canonical, framework-independent run model (ADR-0010).

Shaped after OpenLineage run events, so one adapter covers every framework that
already emits OpenLineage (Airflow, Spark, Flink, dbt-ol).
"""

from datetime import datetime
from enum import StrEnum
from typing import Self

from pydantic import Field, model_validator

from dq_rca.domain._base import DomainModel


class RunStatus(StrEnum):
    COMPLETED = "completed"
    FAILED = "failed"
    ABORTED = "aborted"


class DatasetIO(DomainModel):
    dataset: str
    schema_hash: str | None = None
    """``schema_fingerprint`` of the dataset as the run saw it."""


class PipelineRun(DomainModel):
    run_id: str
    job_name: str
    job_version: str | None = None
    batch_id: str | None = None
    status: RunStatus
    started_at: datetime
    finished_at: datetime | None = None
    inputs: list[DatasetIO] = Field(default_factory=list)
    outputs: list[DatasetIO] = Field(default_factory=list)

    @model_validator(mode="after")
    def _finishes_after_start(self) -> Self:
        if self.finished_at is not None and self.finished_at < self.started_at:
            raise ValueError("finished_at is before started_at")
        return self
