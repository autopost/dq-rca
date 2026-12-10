# Testing and Evaluation Strategy

DQ-RCA combines deterministic code (profiling, detection, classification, prefetch,
validators) with two LLM agents (Root-Cause-Diagnoser, Remediation-Proposer). These two
parts need different kinds of verification:

- **Tests** check that *our code* reacts correctly to any model output. They are
  deterministic and run on every push.
- **Evaluation** checks that *the model's output* is correct. It runs against a real
  LLM, on demand, and its results are published in the README.

Evaluation is possible because faults are injected by our own generator, so **the true
root cause of every incident is known**. Real platforms rarely have this; there, ground
truth has to be reconstructed by hand from postmortems.

---

## 1. Verification layers

| Layer | Verifies | LLM | Runs |
|---|---|---|---|
| **Unit** | Detection checks, baselines, classification (correlation, severity, effective tier), prefetch, grounding validator, contracts | none | every push |
| **Graph** | Routing, retry loops, HITL interrupts, budget exhaustion, escalation | **ScriptedLLM** | every push |
| **Integration** | Profiling SQL, run-event ingestion, `EXPLAIN` validation, `PostgresSaver` resume | ScriptedLLM | every push (Postgres service container) |
| **Eval** | Diagnosis and remediation quality, cost | **real model** | manually (`make eval`), optionally nightly on `main` |

Most logic is pure functions over `domain/` models, so the unit layer needs neither a
database nor an LLM.

---

## 2. LLM substitutes

### Why not a real LLM in CI

- **Secrets:** pull requests from forks have no access to secrets.
- **Non-determinism:** the same prompt gives different outputs, so tests become flaky.
- **Cost and latency** on every push.
- **Edge cases cannot be triggered on demand.** Testing that the grounding check rejects a
  hallucinated evidence reference requires the model to hallucinate. A real model does
  this rarely and unpredictably.

### ScriptedLLM (graph tests)

A test double implementing `BaseChatModel`. Each test declares the model's responses
(tool calls and structured outputs) in advance.

```python
def test_ungrounded_hypothesis_is_rejected_and_retried():
    llm = ScriptedLLM(
        [
            # attempt 1: cites a non-existent evidence id (simulated hallucination)
            Diagnosis(
                hypotheses=[
                    Hypothesis(
                        cause=RootCause.TRANSFORMATION_BUG,
                        statement="Deploy of payments_api broke orders",
                        confidence=0.8,
                        supporting_evidence=["chg:999"],
                    )
                ]
            ),
            # attempt 2: grounded answer
            Diagnosis(
                hypotheses=[
                    Hypothesis(
                        cause=RootCause.UPSTREAM_SCHEMA_CHANGE,
                        statement="orders_service v2.3 renamed customer_id to cust_id",
                        confidence=0.9,
                        supporting_evidence=["chg:42", "run:b31:schema"],
                    )
                ]
            ),
        ]
    )

    result = run_incident_graph(incident=rename_incident(), llm=llm)

    assert result["diagnosis_attempts"] == 2
    assert result["diagnosis"].primary.cause == RootCause.UPSTREAM_SCHEMA_CHANGE
    assert "chg:999" in llm.received[1].text  # critique was fed back to the model
```

Other graph tests follow the same pattern:

- confidence below threshold → graph stops at `interrupt()` (HITL #1)
- proposed SQL fails `EXPLAIN` → Proposer retried with the error message
- both attempts fail → `escalation` with partial result
- severity SEV3/SEV4 → HITL #2 skipped

### Recorded responses (keyless demo)

`make demo` must work without an API key. The demo uses responses recorded from a real
eval run, **keyed by scenario + graph node, not by request hash**, so prompt changes
do not break them (they become stale and are refreshed by the next `make eval`).
Output is labeled explicitly, e.g. `LLM mode: replay (recorded from <model> on <date>)`.

### Rejected: request-hash cassettes (VCR-style)

Every prompt change invalidates the cassette and forces a re-record with a key.
Cassettes produce noisy diffs, cannot produce edge cases on demand, and replaying past
responses does not detect model or prompt regressions. They add nothing that the
layers above do not already cover.

---

## 3. Evaluation design

### 3.1 Scenarios with ground truth

```yaml
# config/scenarios/column_rename.yaml
id: column_rename
at_batch: { randint: [28, 33] }          # onset varies per seed
inject:
  fault: rename_column
  target: raw.orders                     # the target is the expected origin
  params:
    from: customer_id
    to: { choice: [cust_id, customer_ref, client_id] }
  change_event:                          # the causal change
    kind: deploy
    target: src.orders_service
    description: "Release {version}: customer API v2 rollout"

distractors:                             # red herrings, placed relative to the onset
  - { kind: deploy, target: src.payments_api, offset: 0, description: "Release {version}: 3DS flow update" }
  - { kind: config_change, target: bi.revenue_dashboard, offset: -1, description: Revenue dashboard filters reworked }

expected:
  cause: upstream_schema_change
```

`dq-rca sim run <scenario> --seed N` resolves the random values, runs the pipeline and
writes the ground truth (origin, cause, causal change id) to `sim.injected_faults`.
Routine change noise is generated across the whole run on top of the planted
distractors. How faults are injected is described in ADR-0016.

| Scenario | Symptom | True cause |
|---|---|---|
| `column_rename` | new column in `raw.orders`, `customer_id` 100% null downstream, `customer_segments` empty | upstream service deploy |
| `unit_change` | `raw.payments.amount` ×100, revenue ×100 downstream; schema unchanged | API release switched euros to cents |
| `partner_feed_outage` | volume −15…30% for 1–3 batches, one region missing; payments still arrive | regional partner feed down (no change event) |
| `duplicate_load` | volume ×2 and duplicate keys in one raw table, propagated to staging | load re-run without dedup |
| `late_arrival` | load 2.5–4 h late; staging batch empty or without payments | upstream delay |
| `partial_null_bug` | null rate +10…20 pp in one staging column; raw is clean | mapping bug in a transformation release |
| `clean` | none (control; same change noise) | none |

**Anti-overfitting measures:**

- Parameters are randomized per seed (which column, which region, magnitude).
- Every scenario contains distractor change events in the same window but off the lineage path.
- Prompts never mention scenario names or injected values.

### 3.2 Experiment axes

Two independent axes:

- **L (integration level): what information DQ-RCA has.** A property of the environment:
  which ports the host platform has connected (see [integration.md](integration.md)).
- **K (tool budget): whether the model may look for more information itself**,
  or must work only with what prefetch provided. A property of the agent.

**L axis:**

| Level | Available to DQ-RCA | Diagnosis of `column_rename` |
|---|---|---|
| L0 | Warehouse profiles + catalog | Three separate incidents; rename recognized by signature in `raw.orders`; no link between them |
| L1 | + runs and lineage | One incident, origin `raw.orders`; input schema changed between runs; *where*, not *why* |
| L2 | + change events | Attributed to `orders_service v2.3`; distractors rejected (off-path / downstream of symptom) |
| L3 | + chat / ticketing sinks | Excluded: changes delivery, not reasoning |

The **tool set depends on L**. At L0 there are no run events, so `compare_schemas(run_a, run_b)`
and `get_run_details` do not exist; only `get_profile_history` and `sample_rows` remain.
K limits calls among the tools available at that level.

**K axis:**

| K | Behavior |
|---|---|
| K=0 | Prefetch + a single LLM call (equivalent to context-stuffing, option (a) in the D3 decision) |
| K=5 | Prefetch + up to 5 tool calls for hypothesis verification and ruling out alternatives |

K=5 covers verifying the hypothesis and rejecting distractors (2–4 calls in `column_rename`) with
headroom. A K sweep (0/2/5/10) to find the saturation point is out of scope for the baseline eval.

### 3.3 Configurations

One variable changes at a time:

```
            K=0        K=5
  L0        ●  ─────── ●  ─┐
  L1        ·          ●   ├─ vary L at K=5 → value of integration
  L2        ●  ─────── ●  ─┘
            └─ vary K at L0 and L2 → value of agency
```

| Comparison | Variable | Question |
|---|---|---|
| L0/K5 → L1/K5 | + lineage | Does lineage enable correlation and origin localization? |
| L1/K5 → L2/K5 | + change events | Do change events enable attribution? |
| L2/K0 → L2/K5 | + tools, full information | Does agency add anything on top of rich prefetch, and at what cost? Hardest test for agency: if it helps here, the benefit is real |
| L0/K0 → L0/K5 | + tools, minimal information | Can agency compensate for missing integration? If it helps most here, the agent is most valuable for platforms without lineage, which is a product argument as well as a technical one |

**Matrix:** 7 scenarios × 3 seeds × 5 configurations ≈ 105 incident-graph runs.
Detection metrics do not depend on L or K and are computed once.

### 3.4 Metrics

**Detection** (deterministic, computed once):

| Metric | Definition |
|---|---|
| Recall | Injected faults with an incident on the correct dataset and batch |
| False positive rate | Incidents raised on `clean` batches. Without a control scenario, precision cannot be measured |
| Time-to-detect | Batch lag before detection (relevant for `late_arrival`) |

**Correlation and localization** (deterministic, depends on L):

| Metric | Definition |
|---|---|
| Incidents per fault | Incidents produced by one fault. Ideal 1.0; higher means an alert storm |
| Origin accuracy | `incident.origin_dataset == expected.origin_dataset` |

**Diagnosis** (LLM):

| Metric | Definition |
|---|---|
| RCA top-1 / top-3 | `expected.cause` is the first / among the first three hypotheses of the *primary* incident: the first one after the onset at the expected origin. A fault without one counts as wrong |
| Attribution | Primary hypothesis cites `expected.causal_change` (meaningful at L2 only) |
| Grounded w/o retry | Incidents with no diagnosis citing evidence that does not exist; a proxy for hallucination rate |
| Well-formed 1st try | Incidents whose diagnoses never broke the submission contract (shape, types). Counted apart from grounding (ADR-0021) |
| Confidence gap | Mean confidence of correct minus incorrect diagnoses. Near zero means confidence is uninformative and the HITL threshold is meaningless |
| HITL rate | Share of incidents that interrupted for human context |

**Remediation** (LLM, structural checks only):

| Metric | Definition |
|---|---|
| Plan valid 1st try | Plans whose SQL passed the policy and `EXPLAIN` without a retry |
| Plan completeness | Containment, correction and prevention all present |
| Correct target | Some action targets the incident's origin dataset |

**Cost:** LLM calls, tokens, and latency per incident. Required to interpret the K axis.

### 3.5 HITL during evaluation

Answering interrupts with ground truth would leak the expected answer. Instead:

- **HITL #1** (request for context): an auto-responder answers "no additional information".
  The interrupt is counted in *HITL rate*.
- **HITL #2** (plan approval): auto-approved and counted.

### 3.6 Output

`make eval` (`dq-rca eval --budget 3.0`) appends one JSON line per scenario, seed and
configuration to `evals/results/<date>_<model>/runs.jsonl`, rebuilds `summary.md` from
it, and records the `L2/K5` model responses to `evals/recordings/` for `make demo`.
It is resumable and stops at the budget (ADR-0021). The tables cover diagnosis,
remediation and cost, and RCA top-1 per scenario.

Values are reported as **fractions (e.g. 17/18), not percentages**: with this sample size
a percentage implies more precision than the data supports. Every result records the
model id, date, and commit sha.

---

## 4. Limitations

- **No judgement of free text.** Correctness is categorical only (cause enum, dataset id,
  change id). LLM-as-judge is deliberately not used: it would add a second
  non-deterministic layer that itself needs validation.
- **No semantic SQL check.** `EXPLAIN` proves the query is valid against the schema,
  not that it fixes the data.
- **Optimistic by construction.** The same author wrote the faults and the detectors.
  Randomization and distractors reduce this bias but do not remove it.
- **Small sample.** Results indicate direction and order of magnitude, not statistical significance.

**Planned mitigation (held-out scenarios):** after prompts are frozen, add 1–2 new
scenario variants that were not seen during prompt development and report them separately.
