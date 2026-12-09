"""Command-line entry point.

``sim`` (generator), ``detect`` (detection only, no LLM), ``investigate`` (detection and
agents on the live model), ``incidents``, ``report`` and ``resume`` (HITL). Settings such
as ``ANTHROPIC_API_KEY`` and ``DQ_RCA_DATABASE_URL`` may come from a ``.env`` file.
"""

import os
from collections.abc import Callable
from pathlib import Path
from typing import Annotated

import psycopg
import typer
from dotenv import load_dotenv
from langchain_core.language_models import BaseChatModel

from dq_rca import __version__
from dq_rca.adapters.catalog.yaml_catalog import YamlCatalogSource
from dq_rca.adapters.changes.native import NativeChangeEventSource
from dq_rca.adapters.checkpoint import postgres_checkpointer
from dq_rca.adapters.clock import SystemClock
from dq_rca.adapters.human.console import ConsoleHumanGate, resume_hint
from dq_rca.adapters.llm import DEFAULT_MODEL, UsageTracker, live_model
from dq_rca.adapters.sinks.markdown import MarkdownFileSink
from dq_rca.adapters.store.postgres import PostgresStateStore
from dq_rca.adapters.warehouse.postgres import PostgresRowSampler, PostgresSqlValidator
from dq_rca.agents.prefetch import PrefetchSources
from dq_rca.domain import (
    Catalog,
    HumanRequestKind,
    HumanResponse,
    Incident,
    IncidentReport,
    IncidentStatus,
    IntegrationLevel,
)
from dq_rca.evaluation.lockstep import DetectionRun, run_detection
from dq_rca.generator.scenario import ScenarioSpec, load_scenarios
from dq_rca.generator.simulation import reset, simulate
from dq_rca.graph.incident import AgentConfig, IncidentGraphDeps
from dq_rca.graph.investigator import Investigator
from dq_rca.ports import Clock
from dq_rca.reporting import render_markdown

DEFAULT_DATABASE_URL = "postgresql://dq_rca:dq_rca@localhost:5432/dq_rca"

app = typer.Typer(
    help="DQ-RCA: root-cause analysis for data-quality incidents", no_args_is_help=True
)
sim_app = typer.Typer(help="Simulated pipeline and fault injection.", no_args_is_help=True)
app.add_typer(sim_app, name="sim")

DatabaseUrl = Annotated[
    str, typer.Option(envvar="DQ_RCA_DATABASE_URL", help="PostgreSQL connection URL.")
]
ScenariosDir = Annotated[Path, typer.Option(help="Directory with scenario YAML files.")]
SqlDir = Annotated[Path, typer.Option(help="Directory with the schema SQL files.")]
CatalogPath = Annotated[Path, typer.Option(help="Catalog YAML file.")]
ReportsDir = Annotated[Path, typer.Option(help="Directory for Markdown incident reports.")]


@app.callback()
def main() -> None:
    """Detect, diagnose and propose fixes for data-quality incidents."""
    load_dotenv()  # does not override variables already set


@app.command()
def version() -> None:
    """Print the installed version."""
    typer.echo(__version__)


@sim_app.command("list")
def sim_list(scenarios_dir: ScenariosDir = Path("config/scenarios")) -> None:
    """List available scenarios."""
    for spec in load_scenarios(scenarios_dir).values():
        typer.echo(f"{spec.id:<22} {spec.expected.cause}")


@sim_app.command("reset")
def sim_reset(
    database_url: DatabaseUrl = DEFAULT_DATABASE_URL, sql_dir: SqlDir = Path("sql")
) -> None:
    """Drop and re-create the simulated platform (raw, staging, mart, meta, sim)."""
    with _connect(database_url) as conn:
        reset(conn, sql_dir)
    typer.echo("Simulated platform reset.")


@sim_app.command("run")
def sim_run(
    scenario: Annotated[str, typer.Argument(help="Scenario id, see `dq-rca sim list`.")],
    seed: Annotated[int, typer.Option(help="Random seed.")] = 1,
    database_url: DatabaseUrl = DEFAULT_DATABASE_URL,
    scenarios_dir: ScenariosDir = Path("config/scenarios"),
    sql_dir: SqlDir = Path("sql"),
) -> None:
    """Reset the simulated platform and run one scenario."""
    spec = _scenario(scenarios_dir, scenario)
    resolved = spec.resolve(seed)
    with _connect(database_url) as conn:
        reset(conn, sql_dir)
        result = simulate(conn, resolved)

    typer.echo(f"Scenario {resolved.scenario_id} (seed {seed})")
    typer.echo(f"  batches:  {resolved.total_batches}, onset at {result.onset_batch_id}")
    typer.echo(f"  runs:     {result.runs}")
    typer.echo(f"  changes:  {result.changes}")
    for dataset, count in result.row_counts.items():
        typer.echo(f"  {dataset:<26} {count:>7} rows")
    typer.echo("Ground truth written to sim.injected_faults (never read by DQ-RCA).")


@app.command()
def detect(
    scenario: Annotated[str, typer.Argument(help="Scenario id, or 'all'.")],
    seeds: Annotated[str, typer.Option(help="Seeds: '1', '1,2,3' or '100-109'.")] = "1",
    level: Annotated[
        list[IntegrationLevel], typer.Option(help="Integration level; repeatable.")
    ] = [IntegrationLevel.L1],  # noqa: B006
    database_url: DatabaseUrl = DEFAULT_DATABASE_URL,
    scenarios_dir: ScenariosDir = Path("config/scenarios"),
    sql_dir: SqlDir = Path("sql"),
    catalog_path: CatalogPath = Path("config/catalog.yaml"),
) -> None:
    """Run scenarios through detection and classification (no LLM) in lockstep."""
    specs = load_scenarios(scenarios_dir)
    selected = sorted(specs) if scenario == "all" else [_scenario(scenarios_dir, scenario).id]
    catalog = YamlCatalogSource(catalog_path).load()
    runs: list[DetectionRun] = []
    with _connect(database_url) as conn:
        for scenario_id in selected:
            for seed in _parse_seeds(seeds):
                for lvl in level:
                    run = run_detection(
                        conn, specs[scenario_id], seed, lvl, catalog=catalog, sql_dir=sql_dir
                    )
                    runs.append(run)
                    _print_run(run, verbose=len(selected) == 1 and len(level) == 1)
    if len(runs) > 1:
        _print_summary(runs)


@app.command()
def investigate(
    scenario: Annotated[str, typer.Argument(help="Scenario id, see `dq-rca sim list`.")],
    seed: Annotated[int, typer.Option(help="Random seed.")] = 1,
    level: Annotated[IntegrationLevel, typer.Option(help="Integration level.")] = (
        IntegrationLevel.L2
    ),
    tool_budget: Annotated[int, typer.Option(help="K: tool calls per incident.")] = 5,
    database_url: DatabaseUrl = DEFAULT_DATABASE_URL,
    scenarios_dir: ScenariosDir = Path("config/scenarios"),
    sql_dir: SqlDir = Path("sql"),
    catalog_path: CatalogPath = Path("config/catalog.yaml"),
    reports_dir: ReportsDir = Path("reports"),
) -> None:
    """Run a scenario in lockstep; each incident is diagnosed by the live model.

    Incidents that need a human pause durably; the simulation goes on. Answer them
    afterwards with `dq-rca resume`.
    """
    _require_api_key()
    spec = _scenario(scenarios_dir, scenario)
    catalog = YamlCatalogSource(catalog_path).load()
    tracker = UsageTracker()
    model = live_model(callbacks=[tracker])
    sink = MarkdownFileSink(reports_dir)
    with _connect(database_url) as conn:

        def investigator(clock: Clock) -> Callable[[Incident], object]:
            deps = _deps(conn, catalog, clock, model, sink, AgentConfig(tool_budget=tool_budget))
            return Investigator(deps, postgres_checkpointer(database_url))

        run = run_detection(
            conn, spec, seed, level, catalog=catalog, sql_dir=sql_dir, investigator=investigator
        )
        _print_run(run, verbose=False)
        typer.echo(
            f"ground truth: {run.scenario.expected_cause} at {run.scenario.expected_origin or '-'}"
        )
        for incident, _, report in PostgresStateStore(conn).incidents_with_reports():
            _print_incident(incident, report, sink)
    _print_usage(tracker)


@app.command()
def incidents(database_url: DatabaseUrl = DEFAULT_DATABASE_URL) -> None:
    """List incidents and what each is waiting for."""
    with _connect(database_url) as conn:
        rows = PostgresStateStore(conn).incidents_with_reports()
    if not rows:
        typer.echo("No incidents.")
    for incident, opened_at, report in rows:
        typer.echo(f"{opened_at:%m-%d %H:%M}  ", nl=False)
        _print_incident(incident, report, None)


@app.command()
def report(
    incident_id: Annotated[str, typer.Argument(help="Incident id, see `dq-rca incidents`.")],
    database_url: DatabaseUrl = DEFAULT_DATABASE_URL,
) -> None:
    """Print the latest report of an incident as Markdown."""
    with _connect(database_url) as conn:
        found = PostgresStateStore(conn).report(incident_id)
    if found is None:
        raise typer.BadParameter(f"no report for {incident_id!r}")
    typer.echo(render_markdown(found))


@app.command()
def resume(
    incident_id: Annotated[str, typer.Argument(help="Incident id, see `dq-rca incidents`.")],
    answer: Annotated[str | None, typer.Option(help="Answer to a context question.")] = None,
    approve: Annotated[bool, typer.Option(help="Approve the remediation plan.")] = False,
    reject: Annotated[str | None, typer.Option(help="Reject the plan, with the reason.")] = None,
    tool_budget: Annotated[int, typer.Option(help="K: tool calls per incident.")] = 5,
    database_url: DatabaseUrl = DEFAULT_DATABASE_URL,
    catalog_path: CatalogPath = Path("config/catalog.yaml"),
    reports_dir: ReportsDir = Path("reports"),
) -> None:
    """Answer a paused incident; its graph continues from the Postgres checkpoint."""
    with _connect(database_url) as conn:
        store = PostgresStateStore(conn)
        current = store.report(incident_id)
        if current is None or current.pending_request is None:
            raise typer.BadParameter(f"{incident_id!r} is not waiting for a human")
        kind = current.pending_request.kind
        if kind is HumanRequestKind.CONTEXT:
            if answer is None:
                raise typer.BadParameter("this incident asks for context: use --answer")
            response = HumanResponse(incident_id=incident_id, kind=kind, answer=answer)
        else:
            if approve == (reject is not None):
                raise typer.BadParameter("this incident asks for approval: --approve or --reject")
            response = HumanResponse(
                incident_id=incident_id, kind=kind, approved=approve, answer=reject or answer
            )

        _require_api_key()
        tracker = UsageTracker()
        sink = MarkdownFileSink(reports_dir)
        catalog = YamlCatalogSource(catalog_path).load()
        deps = _deps(
            conn,
            catalog,
            SystemClock(),
            live_model(callbacks=[tracker]),
            sink,
            AgentConfig(tool_budget=tool_budget),
        )
        Investigator(deps, postgres_checkpointer(database_url)).resume(response)
        _print_incident(current.incident, store.report(incident_id), sink)
    _print_usage(tracker)


def _deps(
    conn: psycopg.Connection,
    catalog: Catalog,
    clock: Clock,
    model: BaseChatModel,
    sink: MarkdownFileSink,
    config: AgentConfig,
) -> IncidentGraphDeps:
    return IncidentGraphDeps(
        model=model,
        sources=PrefetchSources(
            store=PostgresStateStore(conn),
            catalog=catalog,
            clock=clock,
            changes=NativeChangeEventSource(conn),
        ),
        gate=ConsoleHumanGate(),
        sink=sink,
        sampler=PostgresRowSampler(conn),
        validator=PostgresSqlValidator(conn),
        config=config,
    )


def _print_incident(
    incident: Incident, report: IncidentReport | None, sink: MarkdownFileSink | None
) -> None:
    status = report.status.value if report else "detected (not investigated)"
    typer.echo(
        f"{incident.incident_id:<40} {incident.severity.value}  "
        f"{incident.anomaly_type.value:<13} {status}"
    )
    if report is None:
        return
    if report.diagnosis is not None:
        primary = report.diagnosis.primary
        typer.echo(f"    diagnosis: {primary.cause.value} ({primary.confidence:.0%})")
    if report.plan is not None:
        approval = {True: "approved", False: "rejected", None: "not approved"}
        typer.echo(
            f"    plan: {len(report.plan.actions)} actions, {approval[report.plan_approved]}"
        )
    if report.pending_request is not None:
        typer.echo(f"    waiting: {report.pending_request.question}")
        typer.echo(f"    {resume_hint(report.pending_request)}")
    if sink is not None and report.status is not IncidentStatus.AWAITING_HUMAN:
        typer.echo(f"    report: {sink.path(incident.incident_id)}")


def _print_usage(tracker: UsageTracker) -> None:
    usage = tracker.usage
    typer.echo(
        f"{DEFAULT_MODEL}: {usage.calls} calls, {usage.input_tokens} input and "
        f"{usage.output_tokens} output tokens, ${usage.cost(DEFAULT_MODEL):.4f}"
    )


def _require_api_key() -> None:
    if not os.environ.get("ANTHROPIC_API_KEY"):
        raise typer.BadParameter(
            "ANTHROPIC_API_KEY is not set; put it in .env (see .env.example) or export it"
        )


def _print_run(run: DetectionRun, *, verbose: bool) -> None:
    s = run.scenario
    typer.echo(
        f"{s.scenario_id:<20} seed {s.seed:<4} {run.level.value}  "
        f"onset b{s.at_batch:04d}  expected {s.expected_origin or '-':<24} "
        f"detected {'yes' if run.detected else 'no ' if s.fault else '-  '}  "
        f"false alarms {len(run.false_alarms)}  incidents {len(run.incidents)}"
    )
    if not verbose:
        return
    for opened in run.incidents:
        i = opened.incident
        typer.echo(
            f"  {opened.opened_at:%m-%d %H:%M}  {i.incident_id:<40} {i.severity.value}  "
            f"{i.anomaly_type.value:<13} tier {i.effective_tier.value}  "
            f"findings {len(i.findings)}  ongoing {len(i.ongoing_batches)}"
        )
        for finding in i.findings[:6]:
            typer.echo(
                f"      {finding.dataset:<26} {finding.rule_source.value:<8} {finding.detail}"
            )


def _print_summary(runs: list[DetectionRun]) -> None:
    faulty = [r for r in runs if r.scenario.fault is not None]
    clean = [r for r in runs if r.scenario.fault is None]
    typer.echo("")
    for lvl in sorted({r.level for r in runs}):
        level_faulty = [r for r in faulty if r.level is lvl]
        level_runs = [r for r in runs if r.level is lvl]
        level_clean = [r for r in clean if r.level is lvl]
        typer.echo(
            f"{lvl.value}: detected {sum(r.detected for r in level_faulty)}/{len(level_faulty)}"
            f"  false alarms {sum(len(r.false_alarms) for r in level_runs)} in {len(level_runs)}"
            f" runs ({sum(len(r.false_alarms) for r in level_clean)} in clean)"
        )


def _parse_seeds(value: str) -> list[int]:
    seeds: list[int] = []
    for part in value.split(","):
        low, _, high = part.partition("-")
        seeds += range(int(low), int(high or low) + 1)
    return seeds


def _scenario(scenarios_dir: Path, scenario_id: str) -> ScenarioSpec:
    scenarios = load_scenarios(scenarios_dir)
    if scenario_id not in scenarios:
        raise typer.BadParameter(f"unknown scenario {scenario_id!r}; known: {sorted(scenarios)}")
    return scenarios[scenario_id]


def _connect(database_url: str) -> psycopg.Connection:
    return psycopg.connect(database_url, autocommit=True, options="-c TimeZone=UTC")
