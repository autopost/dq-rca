"""Remediation part of the incident graph: plan checks, retries, approval and revision.

The validator is a fake that plans statements the way ``EXPLAIN (VERBOSE)`` reports
them; the real one is tested against Postgres in the integration suite.
"""

from typing import Any

from langchain_core.messages import AIMessage, SystemMessage, ToolMessage
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command

from dq_rca.adapters.clock import ManualClock
from dq_rca.adapters.human.console import RecordingHumanGate
from dq_rca.adapters.llm import ScriptedChatModel, submit, tool_call
from dq_rca.adapters.sinks.markdown import ListSink
from dq_rca.adapters.store.memory import InMemoryStateStore
from dq_rca.agents.prefetch import PrefetchSources
from dq_rca.domain import (
    ActionKind,
    Catalog,
    HumanRequestKind,
    HumanResponse,
    IncidentStatus,
    Severity,
)
from dq_rca.graph.incident import (
    AgentConfig,
    IncidentGraphDeps,
    IncidentState,
    build_incident_graph,
    thread_config,
)
from dq_rca.ports import ExplainResult
from tests.graph.test_incident_graph import NOW, hypothesis, incident, store

THREAD = "inc:b0031:raw.orders"


class FakeSqlValidator:
    def __init__(self) -> None:
        self.statements: list[str] = []

    def explain(self, statement: str) -> ExplainResult:
        self.statements.append(statement)
        if "nope" in statement:
            return ExplainResult(error='column "nope" does not exist')
        keyword = statement.split()[0].lower()
        node = {"update": "Update on raw.orders", "delete": "Delete on raw.orders"}
        return ExplainResult(plan=[node.get(keyword, "Seq Scan on raw.orders")])


def action(phase: str, kind: str, artifact: str, title: str = "step") -> dict[str, Any]:
    return {
        "phase": phase,
        "kind": kind,
        "title": title,
        "artifact": artifact,
        "rationale": "because",
        "risk": "low",
        "reversible": True,
    }


CONTAIN = action("containment", "config", "Pause build_orders_enriched.", "Pause the job")
FIX = action(
    "correction",
    "sql",
    "UPDATE raw.orders SET customer_id = cust_id WHERE batch_id = 'b0031';",
    "Restore customer_id",
)
CHECK = action("correction", "sql", "SELECT count(*) FROM raw.orders WHERE customer_id IS NULL")
PREVENT = action("prevention", "check", "customer_id: { nullable: false }", "Contract")


def plan(*actions: dict[str, Any]) -> AIMessage:
    return tool_call("submit_plan", summary="Map cust_id back and repair b0031.", actions=actions)


DIAGNOSIS = submit(hypotheses=[hypothesis()])


def run(
    responses: list[Any], severity: Severity = Severity.SEV2, **config: Any
) -> tuple[dict[str, Any], ScriptedChatModel, Any, RecordingHumanGate, InMemoryStateStore]:
    model = ScriptedChatModel(responses=[DIAGNOSIS, *responses])
    gate, state = RecordingHumanGate(), store()
    deps = IncidentGraphDeps(
        model=model,
        sources=PrefetchSources(store=state, catalog=Catalog(), clock=ManualClock(NOW)),
        gate=gate,
        sink=ListSink(),
        validator=FakeSqlValidator(),
        config=AgentConfig(tool_budget=0, **config),
    )
    graph = build_incident_graph(deps, InMemorySaver())
    start: IncidentState = {"incident": incident().model_copy(update={"severity": severity})}
    result = graph.invoke(start, thread_config(THREAD))
    return result, model, graph, gate, state


def resume(graph: Any, approved: bool, answer: str | None = None) -> dict[str, Any]:
    response = HumanResponse(
        incident_id=THREAD, kind=HumanRequestKind.APPROVAL, approved=approved, answer=answer
    )
    return graph.invoke(  # type: ignore[no-any-return]
        Command(resume=response.model_dump(mode="json")), thread_config(THREAD)
    )


def test_sev2_plan_is_validated_then_waits_for_approval() -> None:
    paused, _, graph, gate, state = run([plan(CONTAIN, FIX, PREVENT)])

    assert "__interrupt__" in paused
    assert [r.kind for r in gate.requests] == [HumanRequestKind.APPROVAL]
    waiting = state.reports[-1]
    assert waiting.status is IncidentStatus.AWAITING_HUMAN
    assert waiting.pending_request == gate.requests[0]
    assert waiting.plan is not None

    report = resume(graph, approved=True, answer="go")["report"]
    assert report.status is IncidentStatus.PROPOSED
    assert report.plan_approved is True
    assert any("update on raw.orders" in note for note in report.notes)
    assert len(gate.requests) == 1


def test_proposer_starts_its_own_conversation_with_schemas_and_batches() -> None:
    _, model, *_ = run([plan(CONTAIN, FIX)], severity=Severity.SEV3)

    proposer_call = model.received[1]
    assert isinstance(proposer_call[0], SystemMessage)
    assert "remediation planner" in str(proposer_call[0].content)
    brief = str(proposer_call[1].content)
    assert "Affected batches: b0031" in brief
    assert "raw.orders (" in brief
    assert "customer_id text" in brief
    assert model.bound_tools[1] == ["submit_plan"]


def test_explain_error_goes_back_to_the_proposer() -> None:
    broken = {**FIX, "artifact": "UPDATE raw.orders SET nope = 1 WHERE batch_id = 'b0031'"}
    result, model, *_ = run([plan(CONTAIN, broken), plan(CONTAIN, FIX)], severity=Severity.SEV3)

    critique = model.received[2][-1]
    assert isinstance(critique, ToolMessage)
    assert 'action 2: EXPLAIN failed: column "nope" does not exist' in str(critique.content)
    assert result["report"].status is IncidentStatus.PROPOSED
    assert result["plan_attempts"] == 2
    assert result["plan_rejections"] == ['action 2: EXPLAIN failed: column "nope" does not exist']


def test_rewrite_without_containment_is_rejected() -> None:
    result, model, *_ = run([plan(FIX), plan(CONTAIN, FIX)], severity=Severity.SEV3)
    assert "no containment action" in str(model.received[2][-1].content)
    assert result["report"].plan.actions[0].phase.value == "containment"


def test_ddl_that_survives_retries_becomes_an_escalation() -> None:
    ddl = {**FIX, "artifact": "ALTER TABLE raw.orders RENAME COLUMN cust_id TO customer_id"}
    result, model, *_ = run([plan(CONTAIN, ddl, CHECK)] * 3, severity=Severity.SEV3)

    report = result["report"]
    kinds = [a.kind for a in report.plan.actions]
    assert kinds == [ActionKind.CONFIG, ActionKind.ESCALATION, ActionKind.SQL]
    assert "ALTER statements are not allowed" in report.plan.actions[1].artifact
    assert report.status is IncidentStatus.PROPOSED
    assert model.calls == 1 + 3


def test_no_valid_plan_escalates_and_keeps_the_diagnosis() -> None:
    no_plan = AIMessage(content="I would pause the job.")
    result, *_ = run([no_plan] * 3, severity=Severity.SEV3)

    report = result["report"]
    assert report.status is IncidentStatus.ESCALATED
    assert report.plan is None
    assert report.diagnosis is not None


def test_rejected_plan_is_revised_once_with_the_comment() -> None:
    _, model, graph, gate, _ = run([plan(CONTAIN, FIX), plan(CONTAIN, FIX, PREVENT)])

    paused = resume(graph, approved=False, answer="also add a contract")
    assert "__interrupt__" in paused
    assert "also add a contract" in str(model.received[2][-1].content)
    assert len(gate.requests) == 2

    report = resume(graph, approved=True)["report"]
    assert report.plan_approved is True
    assert len(report.plan.actions) == 3


def test_second_rejection_escalates() -> None:
    _, _, graph, *_ = run([plan(CONTAIN, FIX), plan(CONTAIN, FIX)])
    resume(graph, approved=False, answer="wrong batch")
    report = resume(graph, approved=False, answer="still wrong")["report"]

    assert report.status is IncidentStatus.ESCALATED
    assert report.plan_approved is False
    assert report.plan is not None


def test_sev3_needs_no_approval() -> None:
    result, _, _, gate, _ = run([plan(CONTAIN, FIX)], severity=Severity.SEV3)
    assert gate.requests == []
    assert result["report"].plan_approved is None
    assert result["report"].status is IncidentStatus.PROPOSED


def test_disabled_gates_say_the_plan_is_not_approved() -> None:
    result, *_ = run([plan(CONTAIN, FIX)], ask_humans=False)
    assert any("not requested" in note for note in result["report"].notes)
