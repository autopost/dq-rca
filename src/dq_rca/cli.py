"""Command-line entry point.

Commands are added as build steps land: ``simulate`` (generator), ``run`` and ``tick``
(event and timer triggers), ``resume`` (HITL), ``eval``.
"""

import typer

from dq_rca import __version__

app = typer.Typer(
    help="DQ-RCA: root-cause analysis for data-quality incidents", no_args_is_help=True
)


@app.callback()
def main() -> None:
    """Detect, diagnose and propose fixes for data-quality incidents."""


@app.command()
def version() -> None:
    """Print the installed version."""
    typer.echo(__version__)
