"""``HumanGate`` implementations for the demo: print to the console, or record (tests).

Delivery only: the human answers with ``dq-rca resume``, which resumes the paused graph
thread from its Postgres checkpoint.
"""

import typer

from dq_rca.domain import HumanRequest, HumanRequestKind


def resume_hint(request: HumanRequest) -> str:
    command = f"dq-rca resume '{request.incident_id}'"
    if request.kind is HumanRequestKind.APPROVAL:
        return f'{command} --approve   or   {command} --reject "why"'
    return f'{command} --answer "..."'


class ConsoleHumanGate:
    def request(self, request: HumanRequest) -> None:
        typer.echo(
            f"[{request.kind.value}] incident {request.incident_id} is waiting for a human:\n"
            f"  {request.question}\n"
            f"  {resume_hint(request)}"
        )


class RecordingHumanGate:
    def __init__(self) -> None:
        self.requests: list[HumanRequest] = []

    def request(self, request: HumanRequest) -> None:
        self.requests.append(request)
