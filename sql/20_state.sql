-- =============================================================================
-- DQ-RCA's own store (owned state).
--
-- In a real deployment this lives in a separate database; DQ-RCA never writes
-- to the observed warehouse. LangGraph checkpoint tables are created separately
-- by PostgresSaver.setup().
-- =============================================================================

CREATE SCHEMA IF NOT EXISTS dq;

-- Run events ingested through RunEventSource. Lineage is derived from what DQ-RCA has
-- seen, so it never knows about runs that have not happened yet.
CREATE TABLE dq.run_events (
    run_id       text        PRIMARY KEY,
    job_name     text        NOT NULL,
    batch_id     text,
    started_at   timestamptz NOT NULL,
    finished_at  timestamptz,
    run          jsonb       NOT NULL    -- serialized domain.PipelineRun
);
CREATE INDEX ON dq.run_events (batch_id);

-- Dataset-level lineage, maintained as run events are ingested.
CREATE TABLE dq.lineage_edges (
    upstream       text        NOT NULL,
    downstream     text        NOT NULL,
    job_name       text        NOT NULL,
    first_seen_at  timestamptz NOT NULL,
    PRIMARY KEY (upstream, downstream, job_name)
);

-- One statistical profile per dataset per batch; the source of learned baselines.
-- A re-profiled batch (e.g. after a re-run) replaces its previous profile.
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

-- Current findings per dataset batch; replaced when the batch is re-profiled.
CREATE TABLE dq.findings (
    finding_id   text        PRIMARY KEY,
    dataset      text        NOT NULL,
    batch_id     text        NOT NULL,
    detected_at  timestamptz NOT NULL,
    finding      jsonb       NOT NULL    -- serialized domain.Finding
);
CREATE INDEX ON dq.findings (batch_id);
CREATE INDEX ON dq.findings (dataset, batch_id);

-- Incidents opened by the classifier. last_seen_at drives deduplication of persistent
-- anomalies (ADR-0018); report is filled by the incident graph (build step 4).
CREATE TABLE dq.incidents (
    incident_id   text        PRIMARY KEY,
    batch_id      text        NOT NULL,
    origin        text        NOT NULL,
    severity      text        NOT NULL,
    opened_at     timestamptz NOT NULL,
    last_seen_at  timestamptz NOT NULL,
    incident      jsonb       NOT NULL,  -- serialized domain.Incident
    report        jsonb                  -- serialized domain.IncidentReport
);
CREATE INDEX ON dq.incidents (batch_id);
CREATE INDEX ON dq.incidents (last_seen_at DESC);
