# Architecture Decision Records

Each record captures one decision: its context, the alternatives considered, and the
consequences accepted. Records are immutable once accepted; a changed decision gets a new
record that supersedes the old one.

| ADR | Decision | Status |
|---|---|---|
| [0001](0001-postgresql-single-store.md) | PostgreSQL as the single store for the demo | Accepted |
| [0002](0002-deterministic-classifier.md) | Deterministic Anomaly-Classifier | Accepted |
| [0003](0003-hybrid-diagnoser.md) | Hybrid Diagnoser: deterministic prefetch + bounded tools | Accepted |
| [0004](0004-llm-substitutes.md) | ScriptedLLM for tests, real model for eval, recorded replay for demo | Accepted |
| [0005](0005-ground-truth-evaluation.md) | Ground-truth evaluation with L × K ablation | Accepted |
| [0006](0006-llm-provider.md) | Claude behind the LangChain chat-model interface | Accepted |
| [0007](0007-micro-batch-processing.md) | Micro-batch processing model | Accepted |
| [0008](0008-runtime-lineage.md) | Runtime lineage emitted by the pipeline | Accepted |
| [0009](0009-native-runner-and-dbt-adapter.md) | Native pipeline runner; dbt via an artifacts adapter | Accepted |
| [0010](0010-openlineage-shaped-run-model.md) | OpenLineage-shaped canonical run model | Accepted |
| [0011](0011-ports-and-integration-levels.md) | Ports for all external inputs; integration levels L0–L3 | Accepted |
| [0012](0012-metrics-first-detection.md) | Metrics-first detection; no row data to the LLM | Accepted |
| [0013](0013-propose-never-apply.md) | Propose, never apply; bounded agent loops | Accepted |
| [0014](0014-domain-independent-of-orchestrator.md) | Domain contracts independent of the orchestrator | Accepted |
| [0015](0015-catalog-discovered-vs-declared.md) | Catalog: discover facts, declare only intent; defaults for undeclared datasets | Accepted |
| [0016](0016-synthetic-pipeline-and-fault-injection.md) | Synthetic pipeline; faults injected where they happen | Accepted |
| [0017](0017-batch-watermarks-and-lockstep-evaluation.md) | Batch watermarks; lockstep evaluation on one clock | Accepted |
| [0018](0018-learned-checks-and-incident-lifecycle.md) | Learned checks, tuned thresholds, persistent-incident deduplication | Accepted |
| [0019](0019-incident-graph-per-thread.md) | One incident graph thread per incident; enforced tool budget; Haiku | Accepted |
| [0020](0020-remediation-validation-and-approval.md) | Remediation SQL checked by policy and EXPLAIN; approval with one revision | Accepted |
| [0021](0021-eval-harness-and-structured-output.md) | Eval harness, recorded replay, tolerant decoding of structured output | Accepted |
| [0022](0022-incident-revision-on-late-data.md) | Revise and re-diagnose an incident when its late data arrives | Accepted |
