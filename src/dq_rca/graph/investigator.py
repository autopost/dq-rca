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
)


class Investigator:
    def __init__(self, deps: IncidentGraphDeps, checkpointer: Any) -> None:
        self._graph = build_incident_graph(deps, checkpointer)

    def __call__(self, incident: Incident) -> IncidentReport | None:
        """Run the graph for a new incident; ``None`` if it paused for a human."""
        start: IncidentState = {"incident": incident}
        return _report(self._graph.invoke(start, thread_config(incident.incident_id)))

    def resume(self, response: HumanResponse) -> IncidentReport | None:
        result = self._graph.invoke(
            Command(resume=response.model_dump(mode="json")),
            thread_config(response.incident_id),
        )
        return _report(result)

    def state(self, incident_id: str) -> dict[str, Any]:
        """The thread's current state values (for evaluation and inspection)."""
        return dict(self._graph.get_state(thread_config(incident_id)).values)

    def waiting(self, incident_id: str) -> list[dict[str, Any]]:
        """Interrupt payloads of a paused thread (the pending ``HumanRequest``)."""
        snapshot = self._graph.get_state(thread_config(incident_id))
        return [i.value for task in snapshot.tasks for i in task.interrupts]


def _report(result: dict[str, Any]) -> IncidentReport | None:
    if "__interrupt__" in result:
        return None
    report = result.get("report")
    return report if isinstance(report, IncidentReport) else None
