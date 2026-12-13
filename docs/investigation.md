# How an Incident Is Investigated

This guide follows one incident from detection to an approved plan: how evidence is
tied to the incident, how the grounding check works, and how a human approves a plan.
The decisions behind each step are in the ADRs linked inline; this document describes
what the code does.

The short version: **correlation is deterministic, reasoning is the model's.** Code
decides which facts belong to an incident and checks everything the agents return. The
LLM is called in two places only, the Root-Cause Diagnoser and the Remediation
Proposer.

## 1. Findings become an incident

The Monitor produces **findings** (`Finding`): one failed check on one dataset in one
batch, for example "`raw.orders`, batch b0031: null rate of `customer_id` is 100%,
baseline 0%". The Classifier (`classification/classifier.py`,
[ADR-0002](adr/0002-deterministic-classifier.md)) groups the findings of **one batch**;
`batch_id` is the primary correlation key.

- **L1+ (lineage known).** Two datasets with findings belong to the same incident when
  one is upstream of the other. The **origin** is the most upstream dataset of the
  group; everything below it is the **blast radius**. Findings in `raw.orders`,
  `staging.orders` and `marts.revenue` become one incident with origin `raw.orders`.
  When two candidates tie, the highest score wins and the others are named in the
  incident's rationale, for the Diagnoser to resolve.
- **L0 (no lineage).** Nothing links datasets, so each dataset with findings gets its
  own incident, cross-referenced as `possibly_related`. This is the alert storm the
  evaluation measures (3.7 incidents per fault at L0, 1.0 at L1+).
- **Deduplication** ([ADR-0018](adr/0018-learned-checks-and-incident-lifecycle.md)).
  A later batch with the same signature continues the open incident
  (`ongoing_batches`) instead of opening a new one.
- **Revision** ([ADR-0022](adr/0022-incident-revision-on-late-data.md)). When late
  data of the same batch arrives and changes the origin's findings, the incident gets a
  new revision and is investigated again on its own thread.

The result is an `Incident` with the keys every later step uses: `batch_id`,
`origin_dataset`, `affected_datasets`, `blast_radius`, `findings`, `integration_level`
and timestamps.

## 2. The incident gathers its evidence

Every fact an agent can use is an `Evidence` item with a stable id. Before the first
model call, a deterministic **prefetch** (`agents/prefetch.py`,
[ADR-0003](adr/0003-hybrid-diagnoser.md)) loads the evidence selected by the incident's
keys:

| Evidence id | How it is tied to the incident | Level |
|---|---|---|
| `finding:<id>` | the incident's own findings | all |
| `catalog:<dataset>` | each affected dataset: tier, owner, PII flag, whether declared | all |
| `profile_history:<dataset>:<column or rows>` | the last 8 batches of the metrics the origin's findings are about (at most 4 dataset/column pairs) | all |
| `lineage:<origin>` | what feeds the origin and what it feeds | L1+ |
| `run:<run_id>` | runs of **the incident's batch** that read or wrote an affected dataset, each compared with the previous run of the same job | L1+ |
| `change:<change_id>` | every change event (deploy, migration, config change) in the last 12 hours | L2+ |

Comparisons that code does reliably are computed here and stated as facts, so the model
reasons over them instead of re-deriving them:

- **Run comparison** (`run_evidence`): "job version changed from v3 (batch b0030) to
  v4", "input gained column `customer_ref`, lost `customer_id`".
- **Where a change sits** (`change_relation`): each change is labelled relative to the
  origin: `the origin dataset itself`, `upstream of the origin`,
  `job that writes the origin dataset`, `job upstream of the origin`,
  `downstream of the origin`, or `not in the lineage of the origin`.

**Unrelated changes are included on purpose.** The prefetch passes every change in the
window, not only those on the origin's lineage. Scenarios contain distractors: in
`column_rename`, a deploy of `src.payments_api` lands in the same batch as the real
cause, a release of `src.orders_service`, and is labelled `not in the lineage of the
origin`. Ruling it out, with a reason, is part of the diagnosis (`ruled_out`). If code
filtered it away, the evaluation would measure the filter, not the reasoning.

### Tools are scoped to the incident

With a tool budget K > 0, the Diagnoser can dig further (`agents/tools.py`). The tools
are built for one incident and every result is again an `Evidence` item with an id, so
what the model learns through a tool can be cited, and the grounding check knows it:

| Tool | Scope | Level |
|---|---|---|
| `get_profile_history` | recent metrics of a dataset or column; rejects unknown datasets and columns | all |
| `get_run_details` | one run, compared with the previous run of its job; rejects unknown run ids | L1+ |
| `compare_schemas` | schema differences between two runs; ids `schema_diff:<run>..<run>` | L1+ |
| `get_upstream_profile` | direct upstream datasets, for the incident's batch only; id `profile:<dataset>@<batch>:upstream` | L1+ |
| `sample_rows` | at most 5 rows of chosen columns, incident's batch only; disabled for PII datasets; id `sample:<dataset>@<batch>` | when a sampler is configured |

A rejected call returns an error message to the model instead of failing the graph. The
budget is enforced by the graph, not by the prompt: after K calls, the model is bound to
`submit_diagnosis` alone and must call it.

## 3. The grounding check

The Diagnoser ends by calling `submit_diagnosis`: ranked hypotheses, each with a cause,
a confidence, a statement and the evidence ids it rests on, plus ruled-out alternatives
with their own evidence. The `ground` node (`graph/incident.py`) then checks, without a
model:

1. **Format.** The arguments are validated against the Pydantic contract. JSON-encoded
   fields are decoded first; nothing else is repaired
   ([ADR-0021](adr/0021-eval-harness-and-structured-output.md), E6). A broken shape is
   a **format failure**.
2. **Citations exist** (`grounding_problems` in `agents/diagnoser.py`). The set of
   cited ids minus the set of evidence ids gathered for this incident must be empty.
   Annotated citations such as `"run:8e09…: job completed"` are first reduced to the id
   they contain (E7). Citing a missing id is a **grounding failure**, the evaluation's
   proxy for hallucination.

What happens next:

- **A check failed.** The model gets a critique, for example "you cited evidence that
  does not exist: run:1234; cite only evidence ids from the incident brief or from tool
  results, copied exactly", and submits again. A malformed submission is also shown the
  expected shape.
- **Retries exhausted** (`max_retries = 2`). The incident **escalates** to a human. No
  unsupported guess reaches the report.
- **Grounded but unsure** (confidence below 0.6, or cause `unknown`). **HITL 1:** the
  diagnosis's open questions go to a human. The answer becomes evidence `human:1`, and
  the Diagnoser runs again with it.
- **Grounded and confident.** The diagnosis goes to the Remediation Proposer.

**Limit.** The check guarantees that cited evidence *exists*, not that it *supports*
the claim. Judging that would need a model again. Whether the conclusions are right is
measured separately, against ground truth, by the evaluation
([evaluation.md](evaluation.md)).

## 4. The plan and its checks

The Remediation Proposer sees the diagnosis, only the evidence the diagnosis cites, and
the current schemas of the origin and the affected datasets. It submits a plan in three
phases (containment, correction, prevention). Before a human sees it, code checks it
([ADR-0020](adr/0020-remediation-validation-and-approval.md)):

- every `sql` or `backfill` action is one SELECT, INSERT, UPDATE or DELETE statement
  (WITH allowed), with no DDL;
- a plan that updates or deletes rows starts with a containment action;
- every statement is run as `EXPLAIN (VERBOSE)` in a read-only transaction that is
  rolled back, so unknown tables and columns are caught by the warehouse itself.

A failing plan goes back to the Proposer as a critique. Actions still failing after
retries are downgraded to escalations with the reason attached, not silently dropped.

Only `sql` and `backfill` actions are checked by code. `config`, `check`, `alert` and
`escalation` actions are free text that only the reviewer checks; see
[Limitations](#7-limitations).

## 5. Approval (HITL 2)

1. **When.** The plan passed its checks and the incident is SEV2 or worse
   (`approval_severity`). Less severe incidents go straight to the report.
2. **`request_approval`** builds a `HumanRequest` with the question ("Approve the
   remediation plan for this SEV1 incident? …") and every action: phase, kind, risk,
   SQL. The report is stored with status `AWAITING_HUMAN`, and the human is notified.
3. **`await_approval`** calls LangGraph's `interrupt()`. The graph stops; its state is
   in the Postgres checkpoint. The process may exit and the pipeline keeps running.
4. **The human answers** from the CLI, from any later process:

   ```bash
   uv run dq-rca incidents                                  # what each incident waits for
   uv run dq-rca report 'inc:b0031:raw.orders'              # the full plan
   uv run dq-rca resume 'inc:b0031:raw.orders' --approve
   uv run dq-rca resume 'inc:b0031:raw.orders' --reject "repair b0031 with a SQL backfill"
   ```

   `resume` loads the thread from the checkpoint and continues it with
   `Command(resume=...)`.
5. **Outcomes.**
   - **Approved:** the report is finalized with the approved plan. Applying it is still
     up to the humans: DQ-RCA never executes a plan
     ([ADR-0013](adr/0013-propose-never-apply.md)).
   - **Rejected once:** the reviewer's comment goes to the Proposer ("A human reviewer
     rejected the plan: … Revise it"); the new plan passes the same checks and comes
     back for approval.
   - **Rejected twice** (`max_revisions = 1`): the incident escalates to the owning
     team with the last comment.

In the first live run of `column_rename`, the first plan had no SQL. It was rejected
with "repair b0031 with a SQL backfill"; the revision had two `UPDATE` statements that
passed `EXPLAIN`, and it was approved.

During the evaluation, humans are simulated: context questions get no answer and plans
are approved, so the metrics show the system without human help. The demo answers
through the CLI (`ConsoleHumanGate`); at integration level L3 the same `HumanGate` port
is implemented with Slack buttons or a web UI, and the graph does not change.

## 6. The chain, end to end

1. Code decides which findings form an incident (batch and lineage).
2. Code decides which evidence belongs to it (batch, affected datasets, origin, time
   window), labels how each fact relates to the origin, and includes the distractors.
3. The Diagnoser reasons over that evidence and must cite it by id.
4. Code checks that the citations exist; failing that, a retry, then escalation.
5. The Proposer plans from the cited evidence only; code checks the SQL with the
   warehouse.
6. A human approves severe plans, and applies them.

## 7. Limitations

**Re-runs are not validated.** Many real fixes are not SQL: re-run a job for one batch,
re-ingest one tenant's data, restart a feed. The Proposer expresses them as
`escalation` or `config` actions in free text, which no code checks; the policy even
rejects a job command written as SQL. In `partner_feed_outage` (one region's orders
missing, the closest scenario to "one tenant did not load"), Haiku's plan had no SQL at
all: flag the batch as incomplete, ask the producer to re-export, re-run `load_orders`
for the batch, add a per-country completeness check. The policy and `EXPLAIN` had
nothing to check, and the fix itself rested on the reviewer alone.

SQL still helps around a re-run: a query that sizes the gap per tenant, a containment
statement that quarantines the partial batch, a verification query to run afterwards.
The re-run itself would need its own check, considered and deferred:

- a structured `rerun` action (`job`, `batch_id`, parameters such as a tenant),
  checked against run metadata: the job exists and writes the origin, the batch exists,
  and a non-idempotent job is preceded by removing the partial data (re-running over a
  partial load is how `duplicate_load` happens);
- optionally, an orchestrator port that validates the DAG and its parameters without
  triggering it, the counterpart of `EXPLAIN`.

**Small segments can go unseen.** Profiles are per dataset. A missing tenant that
contributes 1% of the rows is inside the noise of row-count checks. A distribution
check on a profiled column catches it (`partner_feed_outage` is detected through the
`country` mix), so a tenant needs its key column profiled; checks segmented by tenant
(`segment_by` in a contract) do not exist yet.

**Grounding checks existence, not support.** See [section 3](#3-the-grounding-check).
