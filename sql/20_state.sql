-- =============================================================================
-- DQ-RCA's own store (owned state).
--
-- In a real deployment this lives in a separate database; DQ-RCA never writes
-- to the observed warehouse. LangGraph checkpoint tables are created separately
-- by PostgresSaver.setup().
-- =============================================================================

CREATE SCHEMA IF NOT EXISTS dq;

-- One statistical profile per dataset per batch; the source of learned baselines.
CREATE TABLE dq.profile_history (
    dataset      text        NOT NULL,
    batch_id     text        NOT NULL,
    profiled_at  timestamptz NOT NULL,
    row_count    bigint      NOT NULL,
    schema_hash  text        NOT NULL,
    profile      jsonb       NOT NULL,   -- serialized domain.DatasetProfile
    PRIMARY KEY (dataset, batch_id)
);
CREATE INDEX ON dq.profile_history (dataset, profiled_at DESC);

-- Final outcome of each incident-graph run.
CREATE TABLE dq.incidents (
    incident_id  text        PRIMARY KEY,
    batch_id     text        NOT NULL,
    origin       text        NOT NULL,
    severity     text        NOT NULL,
    status       text        NOT NULL,
    report       jsonb       NOT NULL,   -- serialized domain.IncidentReport
    created_at   timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ON dq.incidents (batch_id);
