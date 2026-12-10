"""Starts and resumes incident-graph threads: one thread per incident (A1).

The checkpointer makes a pause durable: a thread waiting for a human survives process
restarts and is resumed by ``incident_id`` (``dq-rca resume``).
"""

from typing import Any

from langgraph.types import Command

from dq_rca.domain import HumanResponse, Incident, IncidentReport
from dq_rca.graph.incident import (
    IncidentGraphDeps,
    IncidentState,
    build_incident_graph,
    thread_config,
    thread_id,
)


class Investigator:
    def __init__(self, deps: IncidentGraphDeps, checkpointer: Any) -> None:
        self._graph = build_incident_graph(deps, checkpointer)

    def __call__(self, incident: Incident) -> IncidentReport | None:
        """Run the graph for a new incident; ``None`` if it paused for a human."""
        start: IncidentState = {"incident": incident}
        return _report(self._graph.invoke(start, thread_config(thread_id(incident))))

    def resume(self, response: HumanResponse, thread: str) -> IncidentReport | None:
        """Continue the paused ``thread`` (see ``thread_id``) with the human's response."""
        result = self._graph.invoke(
            Command(resume=response.model_dump(mode="json")), thread_config(thread)
        )
        return _report(result)

    def state(self, thread: str) -> dict[str, Any]:
        """The thread's current state values (for evaluation and inspection)."""
        return dict(self._graph.get_state(thread_config(thread)).values)

    def waiting(self, thread: str) -> list[dict[str, Any]]:
        """Interrupt payloads of a paused thread (the pending ``HumanRequest``)."""
        snapshot = self._graph.get_state(thread_config(thread))
        return [i.value for task in snapshot.tasks for i in task.interrupts]


def _report(result: dict[str, Any]) -> IncidentReport | None:
    if "__interrupt__" in result:
        return None
    report = result.get("report")
    return report if isinstance(report, IncidentReport) else None
