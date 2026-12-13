# Glossary

Terms used in the code, the ADRs and the evaluation, grouped by where they first
matter. Each entry says what the term means here; links point to the full account.

## Platform and data

**Batch.** One micro-batch of the pipeline, identified by `batch_id` (`b0031`). The unit
of profiling, detection and correlation: findings of one batch are classified together
([ADR-0007](adr/0007-micro-batch-processing.md)).

**Catalog.** Per-dataset metadata: tier, owner, PII flag, and the declared contract if
there is one. A dataset found in the warehouse but not declared is *discovered* and
gets only learned checks ([ADR-0015](adr/0015-catalog-discovered-vs-declared.md)).

**Change event.** A deploy, migration or config change recorded by the host platform,
with a target and a time. Available from L2. One may be the cause of an incident
(the *causal change*); others in the same window are noise or distractors.

**Contract.** What a dataset owner declares about it in catalog YAML: columns, types,
nullability, ranges, uniqueness. Violations become findings from *declared checks*.

**Host platform.** The data platform DQ-RCA observes: warehouse, catalog, run events,
change events. In this repository it is simulated by the generator.

**Lineage.** Which datasets feed which, derived from run events at runtime
([ADR-0008](adr/0008-runtime-lineage.md)). Needed for correlation, origin and blast
radius; absent at L0.

**Port / adapter.** Hexagonal architecture: the core defines interfaces (ports) such as
`Warehouse`, `RunEvents`, `ChangeEvents`, `HumanGate`; each platform plugs in adapters.
The integration level is which ports are connected
([ADR-0011](adr/0011-ports-and-integration-levels.md)).

**Run event.** The record of one job run in OpenLineage shape: job, version, inputs and
outputs with their schemas, batch, start and end
([ADR-0010](adr/0010-openlineage-shaped-run-model.md)). Available from L1.

**Tier.** Criticality of a dataset declared by its owner: `tier-1` (most critical) to
`tier-3`. Tier-1 and tier-2 datasets are *consumer-facing*.

**Watermark.** The time after which a batch is considered settled: when its first run
opened plus a settle period. At the watermark, missing data becomes a freshness
finding and the batch is classified ([ADR-0017](adr/0017-batch-watermarks-and-lockstep-evaluation.md)).

## Detection

**Baseline.** The learned normal value of a metric (null rate, row count, value mix)
from the profile history of earlier batches.

**Check: declared / learned.** A declared check comes from a contract (a column must not
be null). A learned check compares a metric with its baseline (row count far from
usual). Both produce findings ([ADR-0018](adr/0018-learned-checks-and-incident-lifecycle.md)).

**Finding.** One failed check on one dataset in one batch, with a score: "`raw.orders`,
b0031: null rate of `customer_id` 100%, baseline 0%". Findings are the input of the
Classifier.

**Profile.** Aggregate metrics of one dataset in one batch: row count, null rates,
min/max, distinct counts, value mix. Profiling reads aggregates only, never rows
([ADR-0012](adr/0012-metrics-first-detection.md)).

**Profile history.** The profiles of the same dataset over past batches, kept in the
own store. Baselines are computed from it, and the Diagnoser sees its last 8 batches.

## Incidents

**Alert storm.** One fault producing many incidents, one per affected dataset. What
happens at L0, where nothing links datasets (3.7 incidents per fault in the evaluation).

**Blast radius.** Every dataset downstream of the origin. Defines who is affected and
what a backfill must cover.

**Classifier.** Deterministic code that turns the findings of a batch into incidents:
correlation over lineage, origin, severity, deduplication
([ADR-0002](adr/0002-deterministic-classifier.md)).

**Correlation.** Deciding which findings belong to the same incident. Here: same
`batch_id`, and the datasets are connected by lineage.

**Deduplication.** A later batch with the same signature continues the open incident
(`ongoing_batches`) instead of opening a new one.

**Effective tier.** The most critical tier among the origin and its blast radius. A
fault in a tier-3 raw table that feeds a tier-1 mart has effective tier `tier-1`.

**Incident.** A group of correlated findings with an origin, a blast radius, a severity
and an anomaly type. The unit of investigation: one incident, one graph thread.

**Origin.** The most upstream dataset of an incident: where the fault entered. At L0 it
is just the dataset with findings.

**Revision.** A new version of an incident when late data of the same batch changes the
origin's findings; it is investigated again on its own thread
([ADR-0022](adr/0022-incident-revision-on-late-data.md)).

**Severity (SEV1–SEV4).** From a table, not a model:
`SEVERITY[(effective tier, a consumer-facing dataset already affected)]`. SEV1 is the
worst. `Severity.rank` is the number in the name (`sev2` → 2), so "SEV2 or worse"
means `rank <= 2`.

## The incident graph

**Agent.** Here, an LLM node with a fixed job and a forced final tool call. There are
two: the Root-Cause Diagnoser and the Remediation Proposer. Everything else in the graph
is code.

**Checkpoint / checkpointer.** LangGraph saves the graph's state after every step, in
Postgres. An interrupted graph can be resumed later by another process
([ADR-0019](adr/0019-incident-graph-per-thread.md)).

**Critique.** The message sent back to an agent when code rejects its output, naming
what was wrong ("you cited evidence that does not exist: run:1234"). The agent then
submits again.

**Diagnosis.** The Diagnoser's output: ranked hypotheses, each with a cause, a
confidence, a statement and cited evidence ids, plus ruled-out alternatives.

**Escalation.** Handing the incident to a human team because the system could not
finish: retries exhausted, or a plan rejected twice. An *escalation action* in a plan
is different: a step the owning team must take.

**Evidence.** One fact an agent may use, with a stable id: `finding:…`, `catalog:…`,
`profile_history:…`, `lineage:…`, `run:…`, `change:…`, or a tool result. Agents must
cite these ids. The text of each item is written by code, not by the model.

**Graph thread.** One LangGraph execution with its own state and checkpoints. Each
incident (and each revision) has its own.

**Grounding check.** Code that checks a diagnosis before it is used: the submission has
the right shape, and every cited evidence id exists in this incident's evidence. A
failure is sent back as a critique; after 2 retries the incident escalates. It checks
that evidence *exists*, not that it *supports* the claim
([investigation.md](investigation.md#3-the-grounding-check)).

**Grounding failure / format failure.** A grounding failure cites evidence that does not
exist: the evaluation's proxy for hallucination. A format failure breaks the submission
contract (wrong shape or types). They are counted separately
([ADR-0021](adr/0021-eval-harness-and-structured-output.md)).

**HITL (human in the loop).** A point where the graph stops with `interrupt()` and waits
for a person. **HITL 1:** the diagnosis is grounded but unsure (confidence below 0.6 or
cause `unknown`); a human is asked for context. **HITL 2:** a plan for a SEV2+ incident
needs approval.

**Hypothesis.** One candidate explanation in a diagnosis: a cause from a fixed list
(`upstream_schema_change`, `upstream_outage`, `upstream_delay`, `semantic_change`,
`transformation_bug`, `duplicate_load`, `unknown`), a confidence, and evidence.

**Hybrid diagnosis.** Deterministic prefetch first, then an LLM that may call tools
within a budget ([ADR-0003](adr/0003-hybrid-diagnoser.md)).

**Interrupt.** LangGraph's mechanism for pausing a graph until a human answers; the
answer arrives with `resume`. Used for HITL 1 and HITL 2.

**Prefetch.** Code that gathers the evidence keyed by the incident (its batch, datasets,
origin, time window) before the first model call, so the model starts with the facts.

**Remediation plan.** The Proposer's output: actions in three phases, *containment*
(stop the damage spreading), *correction* (fix the cause and the data), *prevention*
(make a recurrence impossible or caught earlier). Each action has a kind: `sql`,
`backfill`, `config`, `check`, `alert`, `escalation`. DQ-RCA proposes, never applies
([ADR-0013](adr/0013-propose-never-apply.md)).

**Ruled out.** Alternatives the Diagnoser rejected, each with a reason and evidence.
Distractors are expected to land here.

**SQL policy.** Code rules for `sql` and `backfill` actions: one SELECT, INSERT, UPDATE or
DELETE statement, no DDL, and a plan that changes rows starts with containment
([ADR-0020](adr/0020-remediation-validation-and-approval.md)).

**EXPLAIN validation.** Each SQL statement of a plan is run as `EXPLAIN (VERBOSE)` in a
read-only transaction that is rolled back. The warehouse plans the query without
executing it, so unknown tables and columns are caught.

**Structured output.** The agents answer by calling a tool (`submit_diagnosis`,
`submit_plan`) whose arguments are validated against a Pydantic schema, rather than with
free text.

**Tool budget (K).** How many investigation tool calls the Diagnoser may make. K=0: the
prefetch only, one call. K=5: up to five tool calls. Enforced by the graph: after K
calls only `submit_diagnosis` is offered.

## Evaluation

**Attribution.** Whether the primary hypothesis cites the causal change event. Only
meaningful at L2, where change events exist.

**Configuration.** A pair of integration level and tool budget, such as `L2/K5`. Five
are evaluated: L0/K0, L0/K5, L1/K5, L2/K0, L2/K5.

**Confidence gap.** Mean confidence of correct diagnoses minus that of incorrect ones.
Near zero means the model's confidence says nothing about correctness, and the HITL 1
threshold is meaningless.

**Distractor.** A change event planted near the fault that did not cause it, such as a
deploy of an unrelated service in the same batch. Tests whether the model rules
alternatives out instead of blaming the nearest change.

**Eval harness.** The code that runs the evaluation (`dq-rca eval`, `evaluation/`): for
every scenario, seed and integration level it runs the simulation, investigates each
incident in every configuration, compares the results with the ground truth, and writes
`runs.jsonl` and `summary.md`. It is resumable and stops at a cost budget
([ADR-0021](adr/0021-eval-harness-and-structured-output.md)).

**Fault injection.** The generator breaks the simulated pipeline on purpose, at the
place the fault would really happen: a producer renames a field, a loader runs twice
([ADR-0016](adr/0016-synthetic-pipeline-and-fault-injection.md)).

**Ground truth.** The true cause, origin and causal change of each injected fault,
written by the simulator to `sim.injected_faults` and read only by the harness, after
the run. It is what makes the diagnoses measurable
([ADR-0005](adr/0005-ground-truth-evaluation.md)).

**Integration level (L0–L3).** What the host platform has connected. L0: warehouse and
catalog. L1: plus run events and lineage. L2: plus change events. L3: plus chat and
ticketing ([integration.md](integration.md)).

**Lockstep run.** One simulation per scenario, seed and level, paused whenever an
incident opens so that every configuration investigates the same incident at the same
moment.

**Origin accuracy.** Share of incidents whose origin is the dataset where the fault was
injected.

**Plan valid 1st try / plan complete.** Valid: the plan's SQL passed the policy and
`EXPLAIN` without a retry. Complete: containment, correction and prevention are all
present after retries.

**Primary incident.** The incident a fault is scored on: the first one after the onset
whose origin is the injected dataset. A fault without one counts as wrongly diagnosed.

**RCA top-1 / top-3.** The true cause is the first hypothesis / among the first three of
the primary incident.

**Replay / recording.** The model responses of an eval run, saved per scenario, seed,
configuration and incident, and played back by `ScriptedChatModel` so that `make demo`
runs without an API key. All graph checks still run on replay.

**Scenario.** A YAML file that describes one fault: what to break, where, when, which
distractors to plant, and the expected cause. Seven exist, including `clean`, which has
no fault and measures false alarms.

**ScriptedLLM / ScriptedChatModel.** A fake chat model that returns responses declared
in advance. Used in graph tests to trigger edge cases on demand (a hallucinated
citation, a bad SQL statement) and in replay
([ADR-0004](adr/0004-llm-substitutes.md)).

**Seed.** The number that fixes a scenario's random choices: which batch the fault
starts at, which new column name, which region, how large the shift, and the background
noise. The same scenario with seeds 1, 2 and 3 gives three different but reproducible
cases. Three seeds per scenario means a difference of one or two faults between
configurations is noise.
