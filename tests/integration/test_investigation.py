"""Detection + incident graph end to end on Postgres, with a scripted model.

Real store, real checkpointer, real prefetch from the simulated platform; only the LLM
is scripted. The scripted "model" reads evidence ids from the brief it is given, the
way a real model would have to.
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
from dq_rca.adapters.human.console import RecordingHumanGate
from dq_rca.adapters.llm import ScriptedChatModel, submit
from dq_rca.adapters.sinks.markdown import ListSink
from dq_rca.adapters.store.postgres import PostgresStateStore
from dq_rca.adapters.warehouse.postgres import PostgresRowSampler
from dq_rca.agents.prefetch import PrefetchSources
from dq_rca.domain import Incident, IncidentStatus, IntegrationLevel, RootCause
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


def test_l2_incident_is_diagnosed_from_lockstep_evidence(
    conn: psycopg.Connection, repo_root: Path
) -> None:
    catalog = YamlCatalogSource(repo_root / "config" / "catalog.yaml").load()
    sink, model = ListSink(), ScriptedChatModel(responses=[cite_the_upstream_deploy])

    def investigator(clock: Clock) -> Callable[[Incident], object]:
        deps = IncidentGraphDeps(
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
            config=AgentConfig(tool_budget=0),
        )
        return Investigator(deps, postgres_checkpointer(DATABASE_URL))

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

    [report] = sink.reports
    assert report.status is IncidentStatus.PROPOSED
    assert report.diagnosis is not None
    assert report.diagnosis.primary.cause is RootCause.UPSTREAM_SCHEMA_CHANGE
    brief = str(model.received[0][1].content)
    # The distractor is visible, labelled as off the lineage path.
    assert "bi.revenue_dashboard" in brief
    assert "not in the lineage of the origin" in brief
    # No change from the future: the brief was built when the incident opened.
    [opened] = run.incidents
    change_times = re.findall(
        r"`change:[^`]+`: \S+ of \S+.*? at (\d{4}-\d\d-\d\d \d\d:\d\d)", brief
    )
    assert change_times
    assert max(change_times) <= f"{opened.opened_at:%Y-%m-%d %H:%M}"
    stored = conn.execute("SELECT report IS NOT NULL FROM dq.incidents").fetchone()
    assert stored == (True,)
