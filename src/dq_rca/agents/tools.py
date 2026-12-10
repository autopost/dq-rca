"""Read-only investigation tools for the Diagnoser (ADR-0003).

Every tool returns ``Evidence``: what the model learns through a tool can be cited, and
the grounding check knows about it. Which tools exist depends on the integration level:
without run events (L0) there is nothing to compare between runs.
"""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from dq_rca.agents.evidence import profile_history_evidence, run_evidence, schema_diff
from dq_rca.domain import Catalog, Evidence, EvidenceSource, Incident, PipelineRun
from dq_rca.ports import RowSampler, StateStore

MAX_SAMPLE_ROWS = 5


class ToolError(Exception):
    """A tool call the model can recover from; the message goes back to the model."""


class _Args(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ProfileHistoryArgs(_Args):
    dataset: str
    column: str | None = Field(default=None, description="Omit for row count and lag only.")
    batches: int = Field(default=10, ge=2, le=30)


class RunDetailsArgs(_Args):
    run_id: str


class CompareSchemasArgs(_Args):
    run_a: str = Field(description="Earlier run id.")
    run_b: str = Field(description="Later run id.")


class UpstreamProfileArgs(_Args):
    dataset: str


class SampleRowsArgs(_Args):
    dataset: str
    columns: list[str] = Field(min_length=1, max_length=8)
    limit: int = Field(default=MAX_SAMPLE_ROWS, ge=1, le=MAX_SAMPLE_ROWS)


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    args: type[_Args]
    run: Callable[[Any], Evidence]

    def schema(self) -> dict[str, Any]:
        """Tool definition in the Anthropic format; LangChain passes it through."""
        return {
            "name": self.name,
            "description": self.description,
            "input_schema": self.args.model_json_schema(),
        }


class InvestigationTools:
    def __init__(
        self,
        incident: Incident,
        store: StateStore,
        catalog: Catalog,
        sampler: RowSampler | None,
    ) -> None:
        self._incident = incident
        self._store = store
        self._catalog = catalog
        self._sampler = sampler

    def specs(self) -> list[ToolSpec]:
        specs = [
            ToolSpec(
                "get_profile_history",
                "Recent per-batch metrics of a dataset (rows, lag) or one of its columns "
                "(null rate, median, top values).",
                ProfileHistoryArgs,
                self._profile_history,
            )
        ]
        if self._incident.integration_level.has_lineage:
            specs += [
                ToolSpec(
                    "get_run_details",
                    "One pipeline run: job, version, batch, inputs and outputs, compared "
                    "with the previous run of the same job.",
                    RunDetailsArgs,
                    self._run_details,
                ),
                ToolSpec(
                    "compare_schemas",
                    "Schema differences of the datasets two runs read and wrote.",
                    CompareSchemasArgs,
                    self._compare_schemas,
                ),
                ToolSpec(
                    "get_upstream_profile",
                    "Profiles of the direct upstream datasets of a dataset, for the "
                    "incident's batch.",
                    UpstreamProfileArgs,
                    self._upstream_profile,
                ),
            ]
        if self._sampler is not None:
            specs.append(
                ToolSpec(
                    "sample_rows",
                    f"Up to {MAX_SAMPLE_ROWS} rows of the incident's batch, selected "
                    "columns only. Not available for datasets that contain PII.",
                    SampleRowsArgs,
                    self._sample_rows,
                )
            )
        return specs

    def execute(self, name: str, arguments: dict[str, Any]) -> Evidence:
        spec = next((s for s in self.specs() if s.name == name), None)
        if spec is None:
            raise ToolError(f"unknown tool {name!r}")
        return spec.run(spec.args.model_validate(arguments))

    def _profile_history(self, args: ProfileHistoryArgs) -> Evidence:
        profiles = self._store.recent_profiles(args.dataset, args.batches)
        if not profiles:
            raise ToolError(f"no profiles for {args.dataset!r}")
        if args.column and args.column not in {c.name for c in profiles[0].columns}:
            raise ToolError(f"{args.dataset!r} has no column {args.column!r}")
        return profile_history_evidence(args.dataset, args.column, profiles)

    def _run_details(self, args: RunDetailsArgs) -> Evidence:
        run = self._run(args.run_id)
        return run_evidence(run, self._store.previous_run(run.job_name, run.started_at))

    def _compare_schemas(self, args: CompareSchemasArgs) -> Evidence:
        a, b = self._run(args.run_a), self._run(args.run_b)
        facts = []
        for label, before, after in (
            ("input", a.inputs, b.inputs),
            ("output", a.outputs, b.outputs),
        ):
            old = {io.dataset: io.columns for io in before}
            for io in after:
                if io.columns is None or old.get(io.dataset) is None:
                    continue
                changes = schema_diff(old[io.dataset] or [], io.columns)
                facts.append(
                    f"{label} {io.dataset}: " + (", ".join(changes) if changes else "no change")
                )
        return Evidence(
            # Short run prefixes: full ids twice made an id models shortened on their own.
            evidence_id=f"schema_diff:{a.run_id[:8]}..{b.run_id[:8]}",
            source=EvidenceSource.RUN,
            summary=f"{a.job_name} {a.batch_id} vs {b.job_name} {b.batch_id}: "
            + ("; ".join(facts) or "no comparable datasets"),
            payload={"run_a": a.run_id, "run_b": b.run_id, "differences": list(facts)},
        )

    def _upstream_profile(self, args: UpstreamProfileArgs) -> Evidence:
        upstream = sorted(self._store.lineage().upstream(args.dataset, max_depth=1))
        batch_id = self._incident.batch_id
        lines = []
        for dataset in upstream:
            profile = self._store.profile(dataset, batch_id)
            if profile is None:
                lines.append(f"{dataset}: not profiled for batch {batch_id} (a source, or missing)")
                continue
            nulls = ", ".join(
                f"{name} null {stats.null_rate:.1%}"
                for name, stats in profile.column_profiles.items()
                if stats.null_rate > 0
            )
            lines.append(f"{dataset}: {profile.row_count} rows; {nulls or 'no nulls'}")
        return Evidence(
            evidence_id=f"profile:{args.dataset}@{batch_id}:upstream",
            source=EvidenceSource.PROFILE_HISTORY,
            summary=f"upstream of {args.dataset} in batch {batch_id}: " + "; ".join(lines),
            payload={"upstream": list(upstream)},
        )

    def _sample_rows(self, args: SampleRowsArgs) -> Evidence:
        assert self._sampler is not None
        spec = self._catalog.spec(args.dataset)
        if spec.pii:
            raise ToolError(f"{args.dataset!r} contains PII; row sampling is disabled")
        profile = self._store.profile(args.dataset, self._incident.batch_id)
        if profile is None:
            raise ToolError(f"{args.dataset!r} has no data for batch {self._incident.batch_id}")
        rows = self._sampler.sample(args.dataset, spec, profile.batch, args.columns, args.limit)
        return Evidence(
            evidence_id=f"sample:{args.dataset}@{self._incident.batch_id}",
            source=EvidenceSource.SAMPLE,
            summary=f"{len(rows)} rows of {args.dataset}: {rows}",
            payload={"rows": rows},
        )

    def _run(self, run_id: str) -> PipelineRun:
        # Accept the evidence id (``run:<id>``), the form the model sees in the brief.
        run = self._store.run(run_id.removeprefix("run:"))
        if run is None:
            raise ToolError(f"unknown run {run_id!r}")
        return run
