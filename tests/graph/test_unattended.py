"""Auto-responder used by the eval and the demo, and replay of recorded responses."""

from pathlib import Path

from langgraph.checkpoint.memory import InMemorySaver

from dq_rca.adapters.clock import ManualClock
from dq_rca.adapters.human.console import RecordingHumanGate
from dq_rca.adapters.llm import ScriptedChatModel, submit
from dq_rca.adapters.llm.replay import Recording, ResponseRecorder
from dq_rca.adapters.sinks.markdown import ListSink
from dq_rca.agents.prefetch import PrefetchSources
from dq_rca.domain import Catalog, HumanRequestKind, IncidentStatus
from dq_rca.evaluation.experiment import NO_CONTEXT, investigate_unattended
from dq_rca.graph.incident import AgentConfig, IncidentGraphDeps
from dq_rca.graph.investigator import Investigator
from tests.graph.test_incident_graph import FINDING, NOW, hypothesis, incident, store
from tests.graph.test_remediation import CONTAIN, FIX, FakeSqlValidator, plan

UNSURE = submit(hypotheses=[hypothesis("unknown", 0.3, FINDING)], open_questions=["Deploy?"])
SURE = submit(hypotheses=[hypothesis("upstream_schema_change", 0.8, FINDING)])


def investigator(model: ScriptedChatModel) -> Investigator:
    deps = IncidentGraphDeps(
        model=model,
        sources=PrefetchSources(store=store(), catalog=Catalog(), clock=ManualClock(NOW)),
        gate=RecordingHumanGate(),
        sink=ListSink(),
        validator=FakeSqlValidator(),
        config=AgentConfig(tool_budget=0),
    )
    return Investigator(deps, InMemorySaver())


def test_both_gates_are_answered_without_ground_truth() -> None:
    model = ScriptedChatModel(responses=[UNSURE, SURE, plan(CONTAIN, FIX)])
    report, requests = investigate_unattended(investigator(model), incident())

    assert report is not None
    assert report.status is IncidentStatus.PROPOSED
    assert report.plan_approved is True
    assert [r.kind for r in requests] == [HumanRequestKind.CONTEXT, HumanRequestKind.APPROVAL]
    assert any(NO_CONTEXT in e.summary for e in report.evidence)


def test_recorded_responses_replay_to_the_same_report(tmp_path: Path) -> None:
    recorder = ResponseRecorder()
    live = ScriptedChatModel(responses=[SURE, plan(CONTAIN, FIX)], callbacks=[recorder])
    original, _ = investigate_unattended(investigator(live), incident())
    Recording("m", "2026-12-10", "abc", {"inc:b0031:raw.orders": recorder.take()}).save(
        tmp_path / "r.json"
    )

    loaded = Recording.load(tmp_path / "r.json")
    replayed, _ = investigate_unattended(
        investigator(ScriptedChatModel(responses=loaded.incidents["inc:b0031:raw.orders"])),
        incident(),
    )
    assert replayed is not None
    assert original is not None
    assert replayed.diagnosis == original.diagnosis
    assert replayed.plan == original.plan
    assert loaded.label() == "replay (recorded from m on 2026-12-10, commit abc)"
