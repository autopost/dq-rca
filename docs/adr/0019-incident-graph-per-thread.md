# ADR-0019: One incident graph thread per incident

**Status:** Accepted · **Date:** 2026-12-09

## Context

The original plan (ADR-0011 era) was one LangGraph "run graph" per detection cycle that
fanned out with `Send` to an incident subgraph per incident. Detection and
classification have since been built as plain code (ADR-0017, ADR-0018), and the agent
part has two properties that do not fit a shared run graph: an incident can pause for
a human for hours (HITL), and an incident's investigation can fail or be retried on
its own.

## Decision

**A1. One graph thread per incident**, `thread_id = incident_id`, started by the
detection runtime through an `on_incident` hook. The runtime does not import LangGraph.

**A2. Flow.** `prefetch` -> `diagnose` <-> `tools` -> `ground` -> optional HITL #1
(`request_context` -> `await_context` -> `diagnose`) -> `report`. A failed grounding
check returns to `diagnose` with a critique, at most `max_retries` (2) times, then
escalates with no diagnosis. The Proposer, validation and HITL #2 follow in the same
shape (ADR-0020).

**A3. HITL #1** triggers once per incident, when the primary hypothesis is `unknown` or
below confidence 0.6. The question is built from the diagnosis's `open_questions`; the
answer becomes evidence `human:1`.

**A4. Prefetch includes every change in the lookback window**, each labelled by
DQ-RCA with its relation to the origin's lineage (the origin itself, upstream,
the job that writes it, downstream, not in the lineage). Off-path changes are shown on
purpose: ruling them out is part of the diagnosis, and hiding them would make the
evaluation trivial. The label is computed from lineage, not from ground truth.

**A5. The tool budget is enforced by the graph.** While calls remain, the model is
bound to the level's tools plus `submit_diagnosis` with `tool_choice="any"`; once K is
spent, only `submit_diagnosis` is bound and forced. K = 0 is the context-stuffing
baseline.

**A6. Model.** `claude-haiku-5-5` for every LLM call. The model rejects `temperature`,
so runs are not deterministic; the eval uses several seeds and reports the spread. No
stronger model is used, including for comparison; the eval records model id, tokens and
cost.

**A9. Investigations run synchronously inside the lockstep step**, so prefetch and
tools see runs, profiles and change events as of the moment the incident opened.

Notifying a human and pausing are separate nodes: a node that is resumed after
`interrupt()` runs again from its start, so a notification inside it would be sent
twice.

## Alternatives considered

- **Run graph with `Send` fan-out.** Natural for parallelism, but one incident waiting
  for approval would hold the whole cycle's thread, and a failure in one branch
  affects the others. Checkpoints and history would mix incidents.
- **Model-controlled loop (ReAct) without a graph-level budget.** Fewer nodes, but the
  budget and retries become prompt instructions instead of guarantees.
- **Structured output via a JSON response format instead of a submit tool.** A tool
  call keeps "investigate" and "conclude" in one action space, so the model decides
  when it is done, and the graph can force the conclusion.

## Consequences

- An incident's thread is its audit trail: every model call, tool result and human
  answer is checkpointed (`PostgresSaver`, tables in the `dq` schema).
- Graph tests run with `ScriptedChatModel` and cover hallucinated evidence ids, invalid
  arguments, exhausted retries, budget enforcement, K = 0, the L0 tool set, and pause and
  resume without repeating the notification.
- Parallel investigation of several incidents is a deployment concern (run threads
  concurrently), not a graph concern.
