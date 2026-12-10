"""Eval harness on Postgres with a scripted model: results, resume, recording, replay."""

import re
from collections.abc import Sequence
from pathlib import Path

import psycopg
import pytest
from langchain_core.callbacks import BaseCallbackHandler
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage

from dq_rca.adapters.catalog.yaml_catalog import YamlCatalogSource
from dq_rca.adapters.llm import ScriptedChatModel, submit, tool_call
from dq_rca.adapters.llm.replay import Recording
from dq_rca.evaluation.experiment import (
    Budget,
    BudgetExceeded,
    EvalConfig,
    load_outcomes,
    recording_name,
    run_eval,
)
from dq_rca.evaluation.metrics import summarize
from dq_rca.generator.scenario import load_scenarios

pytestmark = pytest.mark.integration
L2K0 = EvalConfig.parse("L2/K0")


def respond(messages: list[BaseMessage]) -> AIMessage:
    if "remediation planner" in str(messages[0].content):
        step = {"rationale": "r", "risk": "low", "reversible": True, "phase": "correction"}
        return tool_call(
            "submit_plan",
            summary="s",
            actions=[{**step, "kind": "escalation", "title": "t", "artifact": "ask the owner"}],
        )
    finding = re.search(r"`(finding:[^`]+)`", str(messages[1].content))
    assert finding
    return submit(
        hypotheses=[
            {
                "cause": "upstream_schema_change",
                "statement": "s",
                "confidence": 0.9,
                "supporting_evidence": [finding.group(1)],
            }
        ]
    )


def scripted(callbacks: Sequence[BaseCallbackHandler]) -> BaseChatModel:
    return ScriptedChatModel(responses=[respond] * 50, callbacks=list(callbacks))


def test_eval_writes_resumable_results_and_a_replayable_recording(
    conn: psycopg.Connection, repo_root: Path, tmp_path: Path
) -> None:
    spec = load_scenarios(repo_root / "config" / "scenarios")["column_rename"]
    results = tmp_path / "runs.jsonl"
    common = {
        "catalog": YamlCatalogSource(repo_root / "config" / "catalog.yaml").load(),
        "sql_dir": repo_root / "sql",
        "model_factory": scripted,
        "model_name": "claude-haiku-5-5",
        "results": results,
        "recordings": tmp_path / "recordings",
        "record": ["L2/K0"],
        "today": "2026-12-10",
    }

    [outcome] = run_eval(conn, [spec], [1], [L2K0], budget=Budget(1.0), **common)  # type: ignore[arg-type]

    assert outcome.truth.origin == "raw.orders"
    assert outcome.truth.causal_change is not None
    assert outcome.primary is not None
    assert outcome.primary.causes == ["upstream_schema_change"]
    assert outcome.primary.calls == 2  # diagnosis and plan; the sev1 plan was auto-approved
    summary = summarize([outcome], "L2/K0")
    assert str(summary.rca_top1) == "1/1"
    assert str(summary.attribution) == "0/1"  # the scripted model cites no change

    # Resume: nothing left to run, so no model is called and the budget is not checked.
    again = run_eval(conn, [spec], [1], [L2K0], budget=Budget(0.0), **common)  # type: ignore[arg-type]
    assert again == load_outcomes(results)
    assert len(again) == 1

    recording = Recording.load(tmp_path / "recordings" / recording_name("column_rename", 1, L2K0))
    assert len(recording.incidents[outcome.primary.incident_id]) == 2


def test_budget_stops_before_the_next_investigation(
    conn: psycopg.Connection, repo_root: Path, tmp_path: Path
) -> None:
    spec = load_scenarios(repo_root / "config" / "scenarios")["column_rename"]
    with pytest.raises(BudgetExceeded):
        run_eval(
            conn,
            [spec],
            [1],
            [L2K0],
            catalog=YamlCatalogSource(repo_root / "config" / "catalog.yaml").load(),
            sql_dir=repo_root / "sql",
            model_factory=scripted,
            model_name="claude-haiku-5-5",
            budget=Budget(0.0),
            results=tmp_path / "runs.jsonl",
        )
    assert load_outcomes(tmp_path / "runs.jsonl") == []


def test_late_data_is_diagnosed_again_once_it_arrives(
    conn: psycopg.Connection, repo_root: Path, tmp_path: Path
) -> None:
    spec = load_scenarios(repo_root / "config" / "scenarios")["late_arrival"]
    [outcome] = run_eval(
        conn,
        [spec],
        [1],
        [EvalConfig.parse("L1/K0")],
        catalog=YamlCatalogSource(repo_root / "config" / "catalog.yaml").load(),
        sql_dir=repo_root / "sql",
        model_factory=scripted,
        model_name="claude-haiku-5-5",
        budget=Budget(1.0),
        results=tmp_path / "runs.jsonl",
    )

    revisions = [(i.incident_id, i.revision) for i in outcome.incidents]
    [incident_id] = {i for i, _ in revisions}
    assert sorted(r for _, r in revisions) == [0, 1]
    assert outcome.primary is not None
    assert outcome.primary.revision == 1
    assert incident_id.startswith("inc:")
