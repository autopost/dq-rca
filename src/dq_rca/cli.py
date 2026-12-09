"""Command-line entry point.

Commands are added as build steps land: ``sim`` (generator), ``run`` and ``tick``
(event and timer triggers), ``resume`` (HITL), ``eval``.
"""

from pathlib import Path
from typing import Annotated

import psycopg
import typer

from dq_rca import __version__
from dq_rca.adapters.catalog.yaml_catalog import YamlCatalogSource
from dq_rca.domain import IntegrationLevel
from dq_rca.evaluation.lockstep import DetectionRun, run_detection
from dq_rca.generator.scenario import ScenarioSpec, load_scenarios
from dq_rca.generator.simulation import reset, simulate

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


@app.callback()
def main() -> None:
    """Detect, diagnose and propose fixes for data-quality incidents."""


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
