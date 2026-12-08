from typing import Protocol

from dq_rca.domain import HumanRequest


class HumanGate(Protocol):
    """Notifies a human that the graph is paused and waiting for them.

    Delivery only: the response does not come back through this port. The human resumes
    the paused graph thread with a ``HumanResponse`` (``dq-rca resume`` in the demo; a Slack
    button handler in a real deployment), and the LangGraph checkpointer restores state.
    """

    def request(self, request: HumanRequest) -> None: ...
