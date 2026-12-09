"""Incident graph: one LangGraph thread per incident (``thread_id = incident_id``, A1).

    prefetch -> diagnose <-> tools            (at most K tool calls)
                diagnose -> ground             (deterministic grounding check)
                ground -> diagnose             (critique; at most ``max_retries``)
                ground -> escalate -> report   (retries exhausted)
                ground -> request_context -> await_context -> diagnose   (HITL #1, once)
                ground -> report

State is a ``TypedDict`` whose values are domain models (ADR-0014). Side effects that
must not repeat (notifying a human) sit in a node *before* the one that calls
``interrupt()``, because a node that is resumed runs again from its start.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Annotated, Any, Literal, TypedDict

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, AnyMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_core.messages.tool import ToolCall
from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages
from langgraph.graph.state import CompiledStateGraph
from langgraph.types import interrupt
from pydantic import ValidationError

from dq_rca.agents.diagnoser import (
    SUBMIT_DIAGNOSIS,
    critique,
    grounding_problems,
    incident_brief,
    parse_submission,
    submit_tool,
    system_prompt,
    validation_problems,
)
from dq_rca.agents.evidence import human_evidence
from dq_rca.agents.prefetch import PrefetchSources, prefetch
from dq_rca.agents.tools import InvestigationTools, ToolError
from dq_rca.domain import (
    Diagnosis,
    Evidence,
    HumanRequest,
    HumanRequestKind,
    HumanResponse,
    Incident,
    IncidentReport,
    IncidentStatus,
    IntegrationLevel,
    RootCause,
)
from dq_rca.ports import HumanGate, IncidentSink, RowSampler


def _merge(left: dict[str, Evidence], right: dict[str, Evidence]) -> dict[str, Evidence]:
    return {**left, **right}


def _append(left: list[str], right: list[str]) -> list[str]:
    return [*left, *right]


class IncidentState(TypedDict, total=False):
    incident: Incident
    evidence: Annotated[dict[str, Evidence], _merge]
    messages: Annotated[list[AnyMessage], add_messages]
    tool_calls: int
    attempts: int
    """Diagnosis attempts in the current round; reset when a human adds context."""
    grounded: bool
    diagnosis: Diagnosis | None
    problems: list[str]
    human_asked: bool
    pending_request: HumanRequest | None
    status: IncidentStatus
    notes: Annotated[list[str], _append]
    report: IncidentReport


@dataclass(frozen=True)
class AgentConfig:
    tool_budget: int = 5
    """K: read-only tool calls per incident. K=0 is the context-stuffing baseline."""
    max_retries: int = 2
    """Diagnosis retries after a failed grounding check, before escalation."""
    confidence_threshold: float = 0.6
    """Below this, or for an unknown cause, ask a human once (HITL #1)."""
    ask_humans: bool = True


@dataclass(frozen=True)
class IncidentGraphDeps:
    model: BaseChatModel
    sources: PrefetchSources
    gate: HumanGate
    sink: IncidentSink
    sampler: RowSampler | None = None
    config: AgentConfig = AgentConfig()


LEVEL_NOTES: dict[IntegrationLevel, str] = {
    IntegrationLevel.L0: "Integration level L0 (degraded: no lineage, no run or change "
    "events). The origin is the dataset where the symptom was seen; it may be upstream.",
    IntegrationLevel.L1: "Integration level L1: lineage and runs, but no change events; "
    "the diagnosis can say where, not which change.",
}


def build_incident_graph(
    deps: IncidentGraphDeps, checkpointer: BaseCheckpointSaver[Any] | None = None
) -> CompiledStateGraph[IncidentState, None, IncidentState, IncidentState]:
    config = deps.config

    def tools_for(incident: Incident) -> InvestigationTools:
        return InvestigationTools(incident, deps.sources.store, deps.sources.catalog, deps.sampler)

    def prefetch_node(state: IncidentState) -> IncidentState:
        incident = state["incident"]
        evidence = prefetch(incident, deps.sources)
        note = LEVEL_NOTES.get(incident.integration_level)
        return {
            "evidence": {e.evidence_id: e for e in evidence},
            "messages": [
                SystemMessage(system_prompt(config.tool_budget)),
                HumanMessage(incident_brief(incident, evidence)),
            ],
            "tool_calls": 0,
            "attempts": 0,
            "human_asked": False,
            "notes": [note] if note else [],
        }

    def diagnose(state: IncidentState) -> IncidentState:
        if state.get("tool_calls", 0) < config.tool_budget:
            schemas = [spec.schema() for spec in tools_for(state["incident"]).specs()]
            model = deps.model.bind_tools([*schemas, submit_tool()], tool_choice="any")
        else:
            model = deps.model.bind_tools([submit_tool()], tool_choice=SUBMIT_DIAGNOSIS)
        return {"messages": [model.invoke(state["messages"])]}

    def run_tools(state: IncidentState) -> IncidentState:
        investigation = tools_for(state["incident"])
        used = state.get("tool_calls", 0)
        replies: list[AnyMessage] = []
        found: dict[str, Evidence] = {}
        for call in _last_ai(state).tool_calls:
            if used >= config.tool_budget:
                content = f"Tool budget exhausted. Call {SUBMIT_DIAGNOSIS} now."
            else:
                used += 1
                try:
                    evidence = investigation.execute(call["name"], call["args"])
                    found[evidence.evidence_id] = evidence
                    content = f"`{evidence.evidence_id}`: {evidence.summary}"
                except (ToolError, ValidationError) as error:
                    content = f"Error: {error}"
            replies.append(ToolMessage(content, tool_call_id=_id(call)))
        return {"messages": replies, "evidence": found, "tool_calls": used}

    def ground(state: IncidentState) -> IncidentState:
        calls = _last_ai(state).tool_calls
        submits = [c for c in calls if c["name"] == SUBMIT_DIAGNOSIS]
        replies: list[AnyMessage] = [
            ToolMessage("Ignored: only the first submit_diagnosis counts.", tool_call_id=_id(c))
            for c in calls
            if c is not (submits[0] if submits else None)
        ]
        diagnosis: Diagnosis | None = None
        if not submits:
            problems = [f"you did not call {SUBMIT_DIAGNOSIS}"]
            replies.append(HumanMessage(critique(problems)))
        else:
            try:
                diagnosis = parse_submission(state["incident"].incident_id, submits[0]["args"])
                problems = grounding_problems(diagnosis, state.get("evidence", {}).keys())
            except ValidationError as error:
                problems = validation_problems(error)
            reply = critique(problems) if problems else "Diagnosis accepted."
            replies.insert(0, ToolMessage(reply, tool_call_id=_id(submits[0])))
        update: IncidentState = {
            "messages": replies,
            "attempts": state.get("attempts", 0) + 1,
            "grounded": not problems,
            "problems": problems,
        }
        if not problems:
            update["diagnosis"] = diagnosis
        return update

    def after_ground(
        state: IncidentState,
    ) -> Literal["diagnose", "escalate", "request_context", "report"]:
        if not state.get("grounded"):
            return "diagnose" if state["attempts"] <= config.max_retries else "escalate"
        diagnosis = state.get("diagnosis")
        assert diagnosis is not None
        primary = diagnosis.primary
        unsure = primary.cause is RootCause.UNKNOWN or primary.confidence < (
            config.confidence_threshold
        )
        if unsure and config.ask_humans and not state.get("human_asked"):
            return "request_context"
        return "report"

    def request_context(state: IncidentState) -> IncidentState:
        diagnosis = state.get("diagnosis")
        assert diagnosis is not None
        questions = diagnosis.open_questions or [
            "Was anything changed upstream of this dataset shortly before the anomaly?"
        ]
        request = HumanRequest(
            incident_id=state["incident"].incident_id,
            kind=HumanRequestKind.CONTEXT,
            question=" ".join(questions),
            payload={
                "hypothesis": diagnosis.primary.statement,
                "confidence": diagnosis.primary.confidence,
            },
        )
        deps.gate.request(request)
        return {"pending_request": request}

    def await_context(state: IncidentState) -> IncidentState:
        request = state.get("pending_request")
        assert request is not None
        response = HumanResponse.model_validate(interrupt(request.model_dump(mode="json")))
        evidence = human_evidence(1, request, response)
        return {
            "evidence": {evidence.evidence_id: evidence},
            "messages": [
                HumanMessage(
                    f"A human answered your open questions (evidence `{evidence.evidence_id}`): "
                    f"{response.answer or '(no answer)'}. Revise the diagnosis and call "
                    f"{SUBMIT_DIAGNOSIS} again."
                )
            ],
            "human_asked": True,
            "pending_request": None,
            "attempts": 0,
            "grounded": False,
        }

    def escalate(state: IncidentState) -> IncidentState:
        return {
            "status": IncidentStatus.ESCALATED,
            "diagnosis": None,
            "notes": [
                f"Escalated: no grounded diagnosis after {state['attempts']} attempts "
                f"({'; '.join(state.get('problems', []))})."
            ],
        }

    def report(state: IncidentState) -> IncidentState:
        result = IncidentReport(
            incident=state["incident"],
            status=state.get("status", IncidentStatus.PROPOSED),
            diagnosis=state.get("diagnosis"),
            evidence=_cited_first(state),
            notes=state.get("notes", []),
        )
        deps.sources.store.save_report(result)
        deps.sink.publish(result)
        return {"report": result, "status": result.status}

    graph = StateGraph(IncidentState)
    graph.add_node("prefetch", prefetch_node)
    graph.add_node("diagnose", diagnose)
    graph.add_node("tools", run_tools)
    graph.add_node("ground", ground)
    graph.add_node("request_context", request_context)
    graph.add_node("await_context", await_context)
    graph.add_node("escalate", escalate)
    graph.add_node("report", report)
    graph.add_edge(START, "prefetch")
    graph.add_edge("prefetch", "diagnose")
    graph.add_conditional_edges("diagnose", _after_diagnose, ["tools", "ground"])
    graph.add_edge("tools", "diagnose")
    graph.add_conditional_edges(
        "ground", after_ground, ["diagnose", "escalate", "request_context", "report"]
    )
    graph.add_edge("request_context", "await_context")
    graph.add_edge("await_context", "diagnose")
    graph.add_edge("escalate", "report")
    graph.add_edge("report", END)
    return graph.compile(checkpointer=checkpointer)


def _after_diagnose(state: IncidentState) -> Literal["tools", "ground"]:
    calls = _last_ai(state).tool_calls
    if calls and all(c["name"] != SUBMIT_DIAGNOSIS for c in calls):
        return "tools"
    return "ground"


def _last_ai(state: IncidentState) -> AIMessage:
    message = state["messages"][-1]
    assert isinstance(message, AIMessage)
    return message


def _id(call: ToolCall) -> str:
    return call["id"] or ""


def _cited_first(state: IncidentState) -> list[Evidence]:
    """All evidence, the items the diagnosis cites first."""
    evidence = state.get("evidence", {})
    diagnosis = state.get("diagnosis")
    cited = diagnosis.cited_evidence() if diagnosis else set()
    return sorted(evidence.values(), key=lambda e: (e.evidence_id not in cited, e.evidence_id))


def thread_config(incident_id: str) -> RunnableConfig:
    return {"configurable": {"thread_id": incident_id}}


def pending_interrupts(snapshot_tasks: Sequence[Any]) -> list[Any]:
    return [i for task in snapshot_tasks for i in getattr(task, "interrupts", ())]
