"""``HumanGate`` implementations for the demo: print to the console, or record (tests).

Delivery only: the human answers with ``dq-rca resume``, which resumes the paused graph
thread from its Postgres checkpoint.
"""

import typer

from dq_rca.domain import HumanRequest


class ConsoleHumanGate:
    def request(self, request: HumanRequest) -> None:
        typer.echo(
            f"[{request.kind.value}] incident {request.incident_id} is waiting for a human:\n"
            f"  {request.question}\n"
            f'  answer with: dq-rca resume {request.incident_id} --answer "..."'
        )


class RecordingHumanGate:
    def __init__(self) -> None:
        self.requests: list[HumanRequest] = []

    def request(self, request: HumanRequest) -> None:
        self.requests.append(request)
