-- =============================================================================
-- Simulation ground truth (evaluation only).
--
-- Written by the fault injector, read ONLY by the eval harness. DQ-RCA must
-- never read this schema: doing so would leak the expected answer into the
-- diagnosis. Kept in a separate schema to make that boundary explicit.
-- =============================================================================

CREATE SCHEMA IF NOT EXISTS sim;

CREATE TABLE sim.injected_faults (
    scenario_id      text        NOT NULL,
    seed             integer     NOT NULL,
    batch_id         text        NOT NULL,
    fault            text        NOT NULL,
    target_dataset   text,
    params           jsonb       NOT NULL DEFAULT '{}'::jsonb,
    expected_origin  text,
    expected_cause   text        NOT NULL,
    causal_change_id text,
    injected_at      timestamptz NOT NULL DEFAULT now(),
    CHECK ((fault = 'none') = (target_dataset IS NULL)),
    PRIMARY KEY (scenario_id, seed, batch_id)
);
