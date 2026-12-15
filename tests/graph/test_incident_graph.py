"""Incident graph with a scripted model: routing, budgets, grounding, retries and HITL.

These tests say nothing about answer quality (that is the eval's job); they verify the
guardrails around the model, including against failures a real model rarely produces.
"""

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from langchain_core.messages import ToolMessage
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command

from dq_rca.adapters.clock import ManualClock
from dq_rca.adapters.human.console import RecordingHumanGate
from dq_rca.adapters.llm import ScriptedChatModel, submit, tool_call
from dq_rca.adapters.sinks.markdown import ListSink
from dq_rca.adapters.store.memory import InMemoryStateStore
from dq_rca.agents.prefetch import PrefetchSources, change_relation
from dq_rca.domain import (
    Catalog,
    CheckKind,
    ColumnSchema,
    DatasetIO,
    HumanRequestKind,
    HumanResponse,
    Incident,
    IncidentStatus,
    IntegrationLevel,
    PipelineRun,
    RootCause,
    RunStatus,
    Severity,
    Tier,
)
from dq_rca.graph.incident import (
    AgentConfig,
    IncidentGraphDeps,
    IncidentState,
    build_incident_graph,
    thread_config,
)
from tests.factories import history, make_finding

NOW = datetime(2026, 3, 3, 9, 0, tzinfo=UTC)
FINDING_ID = "raw.orders/b0031/null_rate/customer_id/learned/null_rate"
FINDING = f"finding:{FINDING_ID}"
HISTORY = "profile_history:raw.orders:customer_id"


def schema(*names: str) -> list[ColumnSchema]:
    return [ColumnSchema(name=n, data_type="text") for n in names]


def load_run(batch: int, *fields: str) -> PipelineRun:
    started = NOW - timedelta(hours=31 - batch)
    return PipelineRun(
        run_id=f"run-{batch}",
        job_name="load_orders",
        job_version="1.0.0",
        batch_id=f"b{batch:04d}",
        status=RunStatus.COMPLETED,
        started_at=started,
        finished_at=started + timedelta(seconds=5),
        inputs=[DatasetIO(dataset="src.orders_service", columns=schema(*fields))],
        outputs=[DatasetIO(dataset="raw.orders", columns=schema("order_id", *fields))],
    )


def incident(level: IntegrationLevel = IntegrationLevel.L1) -> Incident:
    return Incident(
        incident_id="inc:b0031:raw.orders",
        batch_id="b0031",
        integration_level=level,
        findings=[make_finding("raw.orders", finding_id=FINDING_ID, check=CheckKind.NULL_RATE)],
        origin_dataset="raw.orders",
        anomaly_type=CheckKind.NULL_RATE,
        severity=Severity.SEV2,
        effective_tier=Tier.TIER_1,
        severity_rationale="test",
    )


def store() -> InMemoryStateStore:
    state = InMemoryStateStore()
    state.save_runs([load_run(30, "customer_id"), load_run(31, "cust_id")])
    for profile in history(10):
        state.save_profile(profile)
    return state


def run_graph(
    responses: list[Any],
    *,
    level: IntegrationLevel = IntegrationLevel.L1,
    config: AgentConfig | None = None,
) -> tuple[dict[str, Any], ScriptedChatModel, Any, RecordingHumanGate, ListSink]:
    model = ScriptedChatModel(responses=responses)
    gate, sink = RecordingHumanGate(), ListSink()
    deps = IncidentGraphDeps(
        model=model,
        sources=PrefetchSources(store=store(), catalog=Catalog(), clock=ManualClock(NOW)),
        gate=gate,
        sink=sink,
        config=config or AgentConfig(propose=False),
    )
    graph = build_incident_graph(deps, InMemorySaver())
    start: IncidentState = {"incident": incident(level)}
    result = graph.invoke(start, thread_config("inc:b0031:raw.orders"))
    return result, model, graph, gate, sink


def hypothesis(
    cause: str = "upstream_schema_change", confidence: float = 0.9, *cited: str
) -> dict[str, Any]:
    return {
        "cause": cause,
        "statement": "orders_service renamed customer_id",
        "confidence": confidence,
        "supporting_evidence": list(cited or [FINDING, "run:run-31"]),
    }


def test_investigates_then_submits_a_grounded_diagnosis() -> None:
    result, model, _, _, sink = run_graph(
        [
            tool_call("get_profile_history", dataset="raw.orders", column="customer_id"),
            submit(hypotheses=[hypothesis("upstream_schema_change", 0.9, FINDING, HISTORY)]),
        ]
    )

    report = result["report"]
    assert report.status is IncidentStatus.PROPOSED
    assert report.diagnosis.primary.cause is RootCause.UPSTREAM_SCHEMA_CHANGE
    assert sink.reports == [report]
    assert result["tool_calls"] == 1
    assert "compare_schemas" in model.bound_tools[0]  # L1 tool set


def test_prefetch_states_the_schema_change_between_runs() -> None:
    result, *_ = run_graph([submit(hypotheses=[hypothesis()])])
    run = result["evidence"]["run:run-31"]
    assert "added cust_id" in run.summary
    assert "removed customer_id" in run.summary


def test_hallucinated_evidence_is_rejected_and_retried() -> None:
    result, model, *_ = run_graph(
        [
            submit(hypotheses=[hypothesis("upstream_schema_change", 0.9, "change:made-up")]),
            submit(hypotheses=[hypothesis()]),
        ]
    )

    assert result["report"].status is IncidentStatus.PROPOSED
    assert result["attempts"] == 2
    rejection = model.received[1][-1]
    assert isinstance(rejection, ToolMessage)
    assert "change:made-up" in str(rejection.content)


def test_invalid_arguments_are_rejected_with_the_validation_errors() -> None:
    result, model, *_ = run_graph(
        [
            submit(hypotheses=[hypothesis("aliens")]),
            submit(hypotheses=[hypothesis()]),
        ]
    )
    assert result["report"].status is IncidentStatus.PROPOSED
    assert "cause" in str(model.received[1][-1].content)


def test_exhausted_retries_escalate_without_a_diagnosis() -> None:
    bad = submit(hypotheses=[hypothesis("upstream_schema_change", 0.9, "run:nope")])
    result, model, *_ = run_graph([bad, bad, bad])

    report = result["report"]
    assert report.status is IncidentStatus.ESCALATED
    assert report.diagnosis is None
    assert model.calls == 1 + AgentConfig().max_retries
    assert any("Escalated" in note for note in report.notes)


def test_tool_budget_is_enforced_by_the_graph() -> None:
    result, model, *_ = run_graph(
        [
            tool_call("get_profile_history", dataset="raw.orders"),
            submit(hypotheses=[hypothesis()]),
        ],
        config=AgentConfig(tool_budget=1, propose=False),
    )
    assert result["tool_calls"] == 1
    assert model.bound_tools[1] == ["submit_diagnosis"]


def test_k0_is_context_stuffing() -> None:
    _, model, *_ = run_graph(
        [submit(hypotheses=[hypothesis()])], config=AgentConfig(tool_budget=0, propose=False)
    )
    assert model.bound_tools[0] == ["submit_diagnosis"]


def test_l0_offers_no_run_tools() -> None:
    _, model, *_ = run_graph(
        [submit(hypotheses=[hypothesis("upstream_schema_change", 0.9, FINDING)])],
        level=IntegrationLevel.L0,
    )
    assert "compare_schemas" not in model.bound_tools[0]
    assert "get_run_details" not in model.bound_tools[0]


def test_low_confidence_asks_a_human_once_and_resumes() -> None:
    unsure = submit(
        hypotheses=[hypothesis("unknown", 0.3, FINDING)],
        open_questions=["Did orders_service deploy recently?"],
    )
    confident = submit(hypotheses=[hypothesis("upstream_schema_change", 0.9, FINDING, "human:1")])
    paused, model, graph, gate, sink = run_graph([unsure, confident])

    assert "__interrupt__" in paused
    assert [r.kind for r in gate.requests] == [HumanRequestKind.CONTEXT]
    assert gate.requests[0].question == "Did orders_service deploy recently?"
    assert sink.reports == []

    answer = HumanResponse(
        incident_id="inc:b0031:raw.orders",
        kind=HumanRequestKind.CONTEXT,
        answer="Yes, v2.3 renamed the customer field.",
    )
    result = graph.invoke(
        Command(resume=answer.model_dump(mode="json")), thread_config("inc:b0031:raw.orders")
    )

    assert result["report"].status is IncidentStatus.PROPOSED
    assert "human:1" in result["evidence"]
    assert len(gate.requests) == 1  # the notification was not repeated on resume
    assert model.calls == 2


@pytest.mark.parametrize(
    ("target", "relation"),
    [
        ("raw.orders", "the origin dataset itself"),
        ("src.orders_service", "upstream of the origin"),
        ("load_orders", "job that writes the origin dataset"),
        ("bi.revenue_dashboard", "not in the lineage of the origin"),
    ],
)
def test_change_relation(target: str, relation: str) -> None:
    lineage = store().lineage()
    assert change_relation(target, "raw.orders", lineage) == relation


def test_tools_accept_run_ids_as_the_model_sees_them() -> None:
    # A real model passed `run:<id>` (the evidence id) to compare_schemas.
    result, *_ = run_graph(
        [
            tool_call("compare_schemas", run_a="run:run-30", run_b="run-31"),
            submit(hypotheses=[hypothesis("upstream_schema_change", 0.9, FINDING)]),
        ]
    )
    [diff] = [e for e in result["evidence"] if e.startswith("schema_diff:")]
    assert "removed customer_id" in result["evidence"][diff].summary


def test_format_and_grounding_failures_are_counted_apart() -> None:
    result, *_ = run_graph(
        [
            submit(hypotheses=[hypothesis("aliens")]),
            submit(hypotheses=[hypothesis("upstream_schema_change", 0.9, "run:nope")]),
            submit(hypotheses=[hypothesis()]),
        ]
    )
    assert result["format_failures"] == 1
    assert result["grounding_failures"] == 1
    assert len(result["diagnosis_rejections"]) == 2
    assert "run:nope" in result["diagnosis_rejections"][1]
