"""Command-line entry point.

Commands are added as build steps land: ``sim`` (generator), ``run`` and ``tick``
(event and timer triggers), ``resume`` (HITL), ``eval``.
"""

from pathlib import Path
from typing import Annotated

import psycopg
import typer

from dq_rca import __version__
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


def _scenario(scenarios_dir: Path, scenario_id: str) -> ScenarioSpec:
    scenarios = load_scenarios(scenarios_dir)
    if scenario_id not in scenarios:
        raise typer.BadParameter(f"unknown scenario {scenario_id!r}; known: {sorted(scenarios)}")
    return scenarios[scenario_id]


def _connect(database_url: str) -> psycopg.Connection:
    return psycopg.connect(database_url, autocommit=True, options="-c TimeZone=UTC")
