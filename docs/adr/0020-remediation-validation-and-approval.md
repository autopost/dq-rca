# ADR-0020: Remediation plans checked by policy and EXPLAIN; approval with one revision

**Status:** Accepted · **Date:** 2026-12-09

## Context

After a grounded diagnosis, the Remediation-Proposer writes a plan: containment,
correction, prevention (ADR-0013). Plans contain SQL a human may run against a
production warehouse, so "the model was told to be careful" is not enough. Severe
incidents also need a human decision before anyone acts on the plan, and that decision
can take hours.

## Decision

**A7. Two layers check SQL, and neither executes it.**

1. *Policy, in code* (`agents/sql_policy.py`): one statement per action, starting with
   SELECT, WITH, INSERT, UPDATE or DELETE. DDL and other commands are rejected: schema
   and job changes belong in a `config` or `escalation` action for the owning team. A
   plan that updates or deletes rows must contain a containment action.
2. *The warehouse* (`SqlValidator` port): `EXPLAIN (VERBOSE)` inside a **read-only**
   transaction that is rolled back. Postgres checks syntax, tables, columns and types
   against the live schema. What a statement writes is read from the plan
   (`Update on raw.orders`), so a DELETE inside a `WITH` is caught. A read-only
   transaction lets Postgres plan DML but refuses to execute it, so even a statement
   that slipped past the policy could not change data.

A failed check goes back to the Proposer as a critique, at most `max_retries` (2)
times. After that, failing SQL actions are **turned into escalations** that carry the
SQL and the reasons; the rest of the plan is kept. If no plan parses at all, the
incident is escalated with its diagnosis and no plan.

**A8. HITL #2 for SEV2 and worse.** The plan is shown to a human who approves or
rejects it with a comment. The first rejection goes back to the Proposer with the
comment (one revision); a second rejection escalates. While a thread waits, an
`awaiting_human` report with the pending question is stored, so `dq-rca incidents`
needs only the store. `dq-rca resume <id> --answer/--approve/--reject` continues the
thread from its Postgres checkpoint, in a new process.

**The Proposer has no investigation tools.** It gets the diagnosis, the evidence the
diagnosis cites, the affected batches and the current schemas of the datasets it may
touch, in its own conversation (it does not inherit the investigation). One forced
`submit_plan` call per attempt.

**Checkpoints are deserialized against an explicit allow-list** of DQ-RCA's domain
types plus LangGraph's safe built-ins, instead of LangGraph's permissive default.

## Alternatives considered

- **A SQL parser (sqlglot) for the policy.** More precise statement typing, but a new
  dependency, and the warehouse's own planner already answers "is this valid here and
  what does it write". The text policy only needs the first keyword and semicolons.
- **Execute in a transaction and roll back** (dry run with row counts). Gives affected
  row counts, but executes the statement, takes locks and fires triggers on a
  production warehouse. Not acceptable for a system that never applies changes.
- **Drop failing actions.** Silently loses intent; an escalation keeps it visible.
- **Unlimited revisions.** A reviewer could loop with the model indefinitely; one
  revision bounds the human's effort, as HITL #1 does.

## Consequences

- Every SQL artifact in an approved plan was planned by the warehouse it targets; the
  report says what each statement would write.
- Plans for SEV3 and SEV4 incidents are not gated; the report says so when a plan
  that needs approval was not put to a human (gates disabled).
- First live run (`column_rename`, L2, Haiku): correct diagnosis, a plan without SQL;
  after a rejection asking for a warehouse backfill, two `UPDATE` statements that
  passed EXPLAIN on the first attempt. Diagnosis, plan, revision: $0.006.
- The live run found a tool inconsistency (one tool accepted `run:<id>`, another did
  not); tools now accept the evidence-id form the model sees.
