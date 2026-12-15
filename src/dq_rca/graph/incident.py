"""Incident graph: one LangGraph thread per incident (``thread_id = incident_id``, A1).

    prefetch -> diagnose <-> tools            (at most K tool calls)
                diagnose -> ground             (deterministic grounding check)
                ground -> diagnose             (critique; at most ``max_retries``)
                ground -> escalate -> report   (retries exhausted)
                ground -> request_context -> await_context -> diagnose   (HITL #1, once)
                ground -> propose -> validate  (policy + EXPLAIN)
                validate -> propose            (critique; at most ``max_retries``)
                validate -> request_approval -> await_approval            (HITL #2, SEV2+)
                await_approval -> propose      (rejected: one revision)
                validate | await_approval -> report

State is a ``TypedDict`` whose values are domain models (ADR-0014). Side effects that
must not repeat (notifying a human) sit in a node *before* the one that calls
``interrupt()``, because a node that is resumed runs again from its start.
"""

import operator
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
from dq_rca.agents.proposer import (
    SUBMIT_PLAN,
    parse_plan,
    plan_brief,
    plan_critique,
    proposer_prompt,
    submit_plan_tool,
)
from dq_rca.agents.sql_policy import PlanValidation, downgrade, validate_plan
from dq_rca.agents.tools import InvestigationTools, ToolError
from dq_rca.domain import (
    ColumnSchema,
    Diagnosis,
    Evidence,
    HumanRequest,
    HumanRequestKind,
    HumanResponse,
    Incident,
    IncidentReport,
    IncidentStatus,
    IntegrationLevel,
    RemediationPlan,
    RootCause,
    Severity,
)
from dq_rca.ports import HumanGate, IncidentSink, RowSampler, SqlValidator


def _merge(left: dict[str, Evidence], right: dict[str, Evidence]) -> dict[str, Evidence]:
    return {**left, **right}


def _append(left: list[str], right: list[str]) -> list[str]:
    return [*left, *right]


class IncidentState(TypedDict, total=False):
    incident: Incident
    evidence: Annotated[dict[str, Evidence], _merge]
    messages: Annotated[list[AnyMessage], add_messages]
    """The Diagnoser's conversation."""
    tool_calls: int
    attempts: int
    """Diagnosis attempts in the current round; reset when a human adds context."""
    grounded: bool
    grounding_failures: Annotated[int, operator.add]
    """Diagnoses citing evidence that does not exist, over the whole thread (eval metric)."""
    format_failures: Annotated[int, operator.add]
    """Diagnoses missing or breaking the submission contract, over the whole thread."""
    diagnosis_rejections: Annotated[list[str], _append]
    """The problems of every rejected diagnosis, in order (eval metric)."""
    diagnosis: Diagnosis | None
    problems: list[str]
    human_asked: bool
    pending_request: HumanRequest | None
    plan_messages: Annotated[list[AnyMessage], add_messages]
    """The Proposer's conversation; separate, so it does not inherit the investigation."""
    plan: RemediationPlan | None
    plan_attempts: int
    """Plan attempts in the current round; reset when a human rejects the plan."""
    plan_problems: list[str]
    plan_failures: Annotated[int, operator.add]
    """Plans rejected by the policy or EXPLAIN, over the whole thread (eval metric)."""
    plan_rejections: Annotated[list[str], _append]
    """The problems of every rejected plan, in order (eval metric)."""
    revisions: int
    """Plans rejected by a human so far."""
    plan_approved: bool | None
    status: IncidentStatus
    notes: Annotated[list[str], _append]
    report: IncidentReport


@dataclass(frozen=True)
class AgentConfig:
    tool_budget: int = 5
    """K: read-only tool calls per incident. K=0 is the context-stuffing baseline."""
    max_retries: int = 2
    """Retries after a failed grounding or plan check, before escalation."""
    confidence_threshold: float = 0.6
    """Below this, or for an unknown cause, ask a human once (HITL #1)."""
    ask_humans: bool = True
    propose: bool = True
    """Run the Remediation-Proposer after a grounded diagnosis."""
    approval_severity: Severity = Severity.SEV2
    """Plans for incidents this severe or worse need a human's approval (HITL #2)."""
    max_revisions: int = 1
    """Revisions after a human rejects a plan, before escalation."""


@dataclass(frozen=True)
class IncidentGraphDeps:
    model: BaseChatModel
    sources: PrefetchSources
    gate: HumanGate
    sink: IncidentSink
    sampler: RowSampler | None = None
    validator: SqlValidator | None = None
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
    store = deps.sources.store

    def tools_for(incident: Incident) -> InvestigationTools:
        return InvestigationTools(incident, store, deps.sources.catalog, deps.sampler)

    # --- Diagnosis ------------------------------------------------------------------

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
        for call in _last_ai(state["messages"]).tool_calls:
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
        submitted, replies = _submission(_last_ai(state["messages"]), SUBMIT_DIAGNOSIS)
        diagnosis: Diagnosis | None = None
        if submitted is None:
            problems = [f"you did not call {SUBMIT_DIAGNOSIS}"]
        else:
            try:
                diagnosis = parse_submission(state["incident"].incident_id, submitted["args"])
                problems = grounding_problems(diagnosis, state.get("evidence", {}).keys())
            except ValidationError as error:
                problems = validation_problems(error)
        update: IncidentState = {
            "messages": _with_verdict(
                replies,
                submitted,
                critique(problems, malformed=diagnosis is None)
                if problems
                else "Diagnosis accepted.",
            ),
            "attempts": state.get("attempts", 0) + 1,
            "grounded": not problems,
            "grounding_failures": 1 if problems and diagnosis is not None else 0,
            "format_failures": 1 if diagnosis is None else 0,
            "diagnosis_rejections": ["; ".join(problems)] if problems else [],
            "problems": problems,
        }
        if not problems:
            update["diagnosis"] = diagnosis
        return update

    def after_ground(
        state: IncidentState,
    ) -> Literal["diagnose", "escalate", "request_context", "propose", "report"]:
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
        return "propose" if config.propose else "report"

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
        return ask(state, request)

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

    # --- Remediation ----------------------------------------------------------------

    def propose(state: IncidentState) -> IncidentState:
        opening: list[AnyMessage] = []
        if not state.get("plan_messages"):
            opening = [SystemMessage(proposer_prompt()), HumanMessage(remediation_brief(state))]
        model = deps.model.bind_tools([submit_plan_tool()], tool_choice=SUBMIT_PLAN)
        response = model.invoke([*state.get("plan_messages", []), *opening])
        return {"plan_messages": [*opening, response]}

    def validate(state: IncidentState) -> IncidentState:
        incident = state["incident"]
        submitted, replies = _submission(_last_ai(state["plan_messages"]), SUBMIT_PLAN)
        plan: RemediationPlan | None = None
        validation = PlanValidation()
        if submitted is None:
            problems = [f"you did not call {SUBMIT_PLAN}"]
        else:
            try:
                plan = parse_plan(incident.incident_id, submitted["args"])
                validation = validate_plan(plan, deps.validator)
                problems = validation.problems()
            except ValidationError as error:
                problems = validation_problems(error)
        attempts = state.get("plan_attempts", 0) + 1
        update: IncidentState = {
            "plan_messages": _with_verdict(
                replies,
                submitted,
                plan_critique(problems, malformed=plan is None) if problems else "Plan accepted.",
            ),
            "plan_attempts": attempts,
            "plan_problems": problems,
            "plan_failures": 1 if problems else 0,
            "plan_rejections": ["; ".join(problems)] if problems else [],
        }
        if plan is not None and (not problems or attempts > config.max_retries):
            if problems:
                plan = downgrade(plan, validation)
                update["notes"] = [
                    f"{len(validation.failing)} SQL action(s) failed validation after "
                    f"{attempts} attempts and were turned into escalations."
                ]
            update["plan"] = plan
            if validation.checked:
                checked = ", ".join(
                    f"action {i + 1} ({what})" for i, what in sorted(validation.checked.items())
                )
                update["notes"] = [
                    *update.get("notes", []),
                    f"SQL checked with EXPLAIN against the warehouse, not executed: {checked}.",
                ]
        elif attempts > config.max_retries:
            update["status"] = IncidentStatus.ESCALATED
            update["notes"] = [
                f"No valid remediation plan after {attempts} attempts ({'; '.join(problems)})."
            ]
        return update

    def after_validate(
        state: IncidentState,
    ) -> Literal["propose", "request_approval", "report"]:
        if state.get("plan") is None:
            return "propose" if state["plan_attempts"] <= config.max_retries else "report"
        if not needs_approval(state["incident"]):
            return "report"
        return "request_approval" if config.ask_humans else "report"

    def needs_approval(incident: Incident) -> bool:
        return incident.severity.rank <= config.approval_severity.rank

    def request_approval(state: IncidentState) -> IncidentState:
        plan = state.get("plan")
        assert plan is not None
        incident = state["incident"]
        request = HumanRequest(
            incident_id=incident.incident_id,
            kind=HumanRequestKind.APPROVAL,
            question=f"Approve the remediation plan for this {incident.severity.value} "
            f"incident? {plan.summary}",
            payload={
                "actions": [
                    {
                        "phase": a.phase.value,
                        "kind": a.kind.value,
                        "title": a.title,
                        "risk": a.risk.value,
                        "artifact": a.artifact,
                    }
                    for a in plan.actions
                ]
            },
        )
        return ask(state, request)

    def await_approval(state: IncidentState) -> IncidentState:
        request = state.get("pending_request")
        assert request is not None
        response = HumanResponse.model_validate(interrupt(request.model_dump(mode="json")))
        comment = response.answer or "(no comment)"
        if response.approved:
            return {
                "plan_approved": True,
                "pending_request": None,
                "notes": [f"Plan approved by a human: {comment}"],
            }
        revisions = state.get("revisions", 0) + 1
        if revisions > config.max_revisions:
            return {
                "plan_approved": False,
                "revisions": revisions,
                "pending_request": None,
                "status": IncidentStatus.ESCALATED,
                "notes": [
                    f"Plan rejected {revisions} times; escalated to the owning team. "
                    f"Last comment: {comment}"
                ],
            }
        return {
            "revisions": revisions,
            "plan": None,
            "plan_attempts": 0,
            "pending_request": None,
            "plan_messages": [
                HumanMessage(
                    f"A human reviewer rejected the plan: {comment}. Revise it and call "
                    f"{SUBMIT_PLAN} again with the whole plan."
                )
            ],
            "notes": [f"Plan rejected by a human: {comment}"],
        }

    def after_approval(state: IncidentState) -> Literal["propose", "report"]:
        return "report" if state.get("plan_approved") is not None else "propose"

    # --- Shared -----------------------------------------------------------------------

    def remediation_brief(state: IncidentState) -> str:
        incident, diagnosis = state["incident"], state.get("diagnosis")
        assert diagnosis is not None
        evidence = state.get("evidence", {})
        cited = [evidence[i] for i in sorted(diagnosis.cited_evidence()) if i in evidence]
        datasets = sorted(
            {incident.origin_dataset, *incident.blast_radius, *incident.affected_datasets}
        )
        schemas: dict[str, list[ColumnSchema]] = {}
        for dataset in datasets:
            latest = store.recent_profiles(dataset, 1)
            if latest:
                schemas[dataset] = latest[0].columns
        return plan_brief(incident, diagnosis, cited, schemas, deps.sources.catalog)

    def ask(state: IncidentState, request: HumanRequest) -> IncidentState:
        """Notify the human and record that the incident waits; the next node pauses."""
        store.save_report(
            build_report(state, IncidentStatus.AWAITING_HUMAN, pending_request=request)
        )
        deps.gate.request(request)
        return {"pending_request": request}

    def report(state: IncidentState) -> IncidentState:
        status = state.get("status", IncidentStatus.PROPOSED)
        notes = []
        if (
            status is IncidentStatus.PROPOSED
            and state.get("plan") is not None
            and needs_approval(state["incident"])
            and state.get("plan_approved") is None
        ):
            notes.append("Approval is required for this severity but was not requested.")
        result = build_report({**state, "notes": [*state.get("notes", []), *notes]}, status)
        store.save_report(result)
        deps.sink.publish(result)
        return {"report": result, "status": result.status, "notes": notes}

    graph = StateGraph(IncidentState)
    graph.add_node("prefetch", prefetch_node)
    graph.add_node("diagnose", diagnose)
    graph.add_node("tools", run_tools)
    graph.add_node("ground", ground)
    graph.add_node("request_context", request_context)
    graph.add_node("await_context", await_context)
    graph.add_node("escalate", escalate)
    graph.add_node("propose", propose)
    graph.add_node("validate", validate)
    graph.add_node("request_approval", request_approval)
    graph.add_node("await_approval", await_approval)
    graph.add_node("report", report)
    graph.add_edge(START, "prefetch")
    graph.add_edge("prefetch", "diagnose")
    graph.add_conditional_edges("diagnose", _after_diagnose, ["tools", "ground"])
    graph.add_edge("tools", "diagnose")
    graph.add_conditional_edges(
        "ground", after_ground, ["diagnose", "escalate", "request_context", "propose", "report"]
    )
    graph.add_edge("request_context", "await_context")
    graph.add_edge("await_context", "diagnose")
    graph.add_edge("escalate", "report")
    graph.add_edge("propose", "validate")
    graph.add_conditional_edges(
        "validate", after_validate, ["propose", "request_approval", "report"]
    )
    graph.add_edge("request_approval", "await_approval")
    graph.add_conditional_edges("await_approval", after_approval, ["propose", "report"])
    graph.add_edge("report", END)
    return graph.compile(checkpointer=checkpointer)


def build_report(
    state: IncidentState, status: IncidentStatus, pending_request: HumanRequest | None = None
) -> IncidentReport:
    return IncidentReport(
        incident=state["incident"],
        status=status,
        diagnosis=state.get("diagnosis"),
        plan=state.get("plan"),
        plan_approved=state.get("plan_approved"),
        pending_request=pending_request,
        evidence=_cited_first(state),
        notes=state.get("notes", []),
    )


def _after_diagnose(state: IncidentState) -> Literal["tools", "ground"]:
    calls = _last_ai(state["messages"]).tool_calls
    if calls and all(c["name"] != SUBMIT_DIAGNOSIS for c in calls):
        return "tools"
    return "ground"


def _submission(message: AIMessage, name: str) -> tuple[ToolCall | None, list[AnyMessage]]:
    """The first call of the submit tool ``name``, and replies to every other call."""
    calls = message.tool_calls
    submits = [c for c in calls if c["name"] == name]
    first = submits[0] if submits else None
    replies: list[AnyMessage] = [
        ToolMessage(f"Ignored: only the first {name} counts.", tool_call_id=_id(c))
        for c in calls
        if c is not first
    ]
    return first, replies


def _with_verdict(
    replies: list[AnyMessage], submitted: ToolCall | None, verdict: str
) -> list[AnyMessage]:
    """Answer the submit call with the verdict, or add it as a message if there was none."""
    if submitted is None:
        return [*replies, HumanMessage(verdict)]
    return [ToolMessage(verdict, tool_call_id=_id(submitted)), *replies]


def _last_ai(messages: Sequence[AnyMessage]) -> AIMessage:
    message = messages[-1]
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


def thread_id(incident: Incident) -> str:
    """One thread per revision: a revised incident is a new investigation (ADR-0022)."""
    if incident.revision == 0:
        return incident.incident_id
    return f"{incident.incident_id}@r{incident.revision}"


def thread_config(thread: str) -> RunnableConfig:
    return {"configurable": {"thread_id": thread}}


def pending_interrupts(snapshot_tasks: Sequence[Any]) -> list[Any]:
    return [i for task in snapshot_tasks for i in getattr(task, "interrupts", ())]
