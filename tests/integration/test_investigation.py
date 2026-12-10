"""Detection + incident graph end to end on Postgres, with a scripted model.

Real store, real checkpointer, real prefetch, real EXPLAIN; only the LLM is scripted.
The scripted "model" reads evidence ids from the brief it is given, the way a real
model would have to. The approval is given from a new ``Investigator``, as a separate
``dq-rca resume`` process would.
"""

import re
from collections.abc import Callable
from pathlib import Path

import psycopg
import pytest
from langchain_core.messages import AIMessage, BaseMessage

from dq_rca.adapters.catalog.yaml_catalog import YamlCatalogSource
from dq_rca.adapters.changes.native import NativeChangeEventSource
from dq_rca.adapters.checkpoint import postgres_checkpointer
from dq_rca.adapters.clock import SystemClock
from dq_rca.adapters.human.console import RecordingHumanGate
from dq_rca.adapters.llm import ScriptedChatModel, submit, tool_call
from dq_rca.adapters.sinks.markdown import ListSink
from dq_rca.adapters.store.postgres import PostgresStateStore
from dq_rca.adapters.warehouse.postgres import PostgresRowSampler, PostgresSqlValidator
from dq_rca.agents.prefetch import PrefetchSources
from dq_rca.domain import (
    HumanRequestKind,
    HumanResponse,
    Incident,
    IncidentStatus,
    IntegrationLevel,
    RootCause,
)
from dq_rca.evaluation.lockstep import run_detection
from dq_rca.generator.scenario import load_scenarios
from dq_rca.graph.incident import AgentConfig, IncidentGraphDeps
from dq_rca.graph.investigator import Investigator
from dq_rca.ports import Clock
from tests.integration.conftest import DATABASE_URL

pytestmark = pytest.mark.integration


def cite_the_upstream_deploy(messages: list[BaseMessage]) -> AIMessage:
    brief = str(messages[1].content)
    finding = re.search(r"`(finding:[^`]+)`", brief)
    deploy = re.search(r"`(change:[^`]+)`: deploy of src\.orders_service[^\n]*upstream", brief)
    assert finding, brief
    assert deploy, brief
    return submit(
        hypotheses=[
            {
                "cause": "upstream_schema_change",
                "statement": "orders_service renamed customer_id in its release",
                "confidence": 0.9,
                "supporting_evidence": [finding.group(1), deploy.group(1)],
            }
        ]
    )


def repair_the_rename(messages: list[BaseMessage]) -> AIMessage:
    brief = str(messages[1].content)
    assert "cust_id" in brief, brief  # the schema the Proposer sees is the live one
    step = {"rationale": "r", "risk": "low", "reversible": True}
    return tool_call(
        "submit_plan",
        summary="Map cust_id back to customer_id and repair the affected batches.",
        actions=[
            {
                **step,
                "phase": "containment",
                "kind": "config",
                "title": "Pause marts",
                "artifact": "Pause build_daily_revenue until raw.orders is repaired.",
            },
            {
                **step,
                "phase": "correction",
                "kind": "backfill",
                "title": "Restore customer_id",
                "artifact": "UPDATE raw.orders SET customer_id = cust_id "
                "WHERE customer_id IS NULL AND cust_id IS NOT NULL",
            },
            {
                **step,
                "phase": "correction",
                "kind": "escalation",
                "title": "Ask team-orders",
                "artifact": "Restore the customer_id field name or announce the rename.",
            },
        ],
    )


def test_l2_incident_is_diagnosed_from_lockstep_evidence(
    conn: psycopg.Connection, repo_root: Path
) -> None:
    catalog = YamlCatalogSource(repo_root / "config" / "catalog.yaml").load()
    sink = ListSink()
    model = ScriptedChatModel(responses=[cite_the_upstream_deploy, repair_the_rename])

    def deps_for(clock: Clock) -> IncidentGraphDeps:
        return IncidentGraphDeps(
            model=model,
            sources=PrefetchSources(
                store=PostgresStateStore(conn),
                catalog=catalog,
                clock=clock,
                changes=NativeChangeEventSource(conn),
            ),
            gate=RecordingHumanGate(),
            sink=sink,
            sampler=PostgresRowSampler(conn),
            validator=PostgresSqlValidator(conn),
            config=AgentConfig(tool_budget=0),
        )

    def investigator(clock: Clock) -> Callable[[Incident], object]:
        return Investigator(deps_for(clock), postgres_checkpointer(DATABASE_URL))

    spec = load_scenarios(repo_root / "config" / "scenarios")["column_rename"]
    run = run_detection(
        conn,
        spec,
        1,
        IntegrationLevel.L2,
        catalog=catalog,
        sql_dir=repo_root / "sql",
        investigator=investigator,
    )

    # A sev1 plan waits for approval; the pause is in Postgres, not in memory.
    assert sink.reports == []
    [opened] = run.incidents
    incident_id = opened.incident.incident_id
    waiting = PostgresStateStore(conn).report(incident_id)
    assert waiting is not None
    assert waiting.status is IncidentStatus.AWAITING_HUMAN
    assert waiting.pending_request is not None
    assert waiting.pending_request.kind is HumanRequestKind.APPROVAL
    count_nulls = "SELECT count(*) FROM raw.orders WHERE customer_id IS NULL"
    nulls_before = conn.execute(count_nulls).fetchone()

    resumed = Investigator(deps_for(SystemClock()), postgres_checkpointer(DATABASE_URL))
    resumed.resume(
        HumanResponse(incident_id=incident_id, kind=HumanRequestKind.APPROVAL, approved=True),
        incident_id,
    )

    [report] = sink.reports
    assert report.status is IncidentStatus.PROPOSED
    assert report.plan_approved is True
    assert any("update on raw.orders" in note for note in report.notes)
    # EXPLAIN planned the UPDATE; nothing was executed.
    assert conn.execute(count_nulls).fetchone() == nulls_before
    assert report.diagnosis is not None
    assert report.diagnosis.primary.cause is RootCause.UPSTREAM_SCHEMA_CHANGE
    brief = str(model.received[0][1].content)
    # The distractor is visible, labelled as off the lineage path.
    assert "bi.revenue_dashboard" in brief
    assert "not in the lineage of the origin" in brief
    # No change from the future: the brief was built when the incident opened.
    change_times = re.findall(
        r"`change:[^`]+`: \S+ of \S+.*? at (\d{4}-\d\d-\d\d \d\d:\d\d)", brief
    )
    assert change_times
    assert max(change_times) <= f"{opened.opened_at:%Y-%m-%d %H:%M}"
    stored = conn.execute("SELECT report IS NOT NULL FROM dq.incidents").fetchone()
    assert stored == (True,)
