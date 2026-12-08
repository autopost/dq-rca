# ADR-0007: Micro-batch processing model

**Status:** Accepted · **Date:** 2026-12-08

## Context

DQ-RCA profiles data and compares profiles with history. That requires a unit of
comparison: a batch. The pipeline could be simulated as batches or as a true stream
(Kafka/Flink).

## Decision

Simulate a micro-batch pipeline. Every row carries `batch_id` and `loaded_at`. Each
DQ-RCA run covers one batch.

## Alternatives considered

- **True streaming.** Realistic for some platforms, but it adds a broker and a stream
  processor to a local demo without changing the design of DQ-RCA itself.

## Consequences

- No streaming infrastructure; deterministic, replayable scenarios.
- The design maps directly onto streaming: a profile is a set of window aggregates, which
  a Flink job can emit per window, and DQ-RCA consumes them through the same
  `DatasetProfile` contract. The README describes this mapping.
