-- =============================================================================
-- Observed metadata (ADR-0008, ADR-0010).
--
-- Written by the pipeline (native runner) or ingested from external sources via
-- RunEventSource / ChangeEventSource adapters. Read by DQ-RCA.
-- The run model follows the shape of OpenLineage run events.
-- =============================================================================

CREATE SCHEMA IF NOT EXISTS meta;

CREATE TABLE meta.pipeline_runs (
    run_id       uuid        PRIMARY KEY,
    job_name     text        NOT NULL,
    job_version  text,
    batch_id     text,
    status       text        NOT NULL CHECK (status IN ('completed', 'failed', 'aborted')),
    started_at   timestamptz NOT NULL,
    finished_at  timestamptz,
    CHECK (finished_at IS NULL OR finished_at >= started_at)
);
CREATE INDEX ON meta.pipeline_runs (batch_id);
CREATE INDEX ON meta.pipeline_runs (job_name, started_at DESC);

-- Datasets read and written by each run, with the schema observed at that moment:
-- a list of {"name", "type"} fields, the shape of OpenLineage's schema facet. A schema
-- change between two runs is evidence of schema drift. Consumers fingerprint it
-- themselves, so run events and profiles compare on the same fingerprint.
CREATE TABLE meta.run_io (
    run_id       uuid  NOT NULL REFERENCES meta.pipeline_runs (run_id) ON DELETE CASCADE,
    dataset      text  NOT NULL,
    direction    text  NOT NULL CHECK (direction IN ('input', 'output')),
    schema       jsonb,
    PRIMARY KEY (run_id, dataset, direction)
);
CREATE INDEX ON meta.run_io (dataset);

-- Dataset-level lineage derived from what runs actually read and wrote.
-- Not maintained by hand: it is a projection of execution facts.
CREATE VIEW meta.lineage_edges AS
SELECT DISTINCT
    i.dataset   AS upstream,
    o.dataset   AS downstream,
    r.job_name
FROM meta.run_io i
JOIN meta.run_io o        ON o.run_id = i.run_id AND o.direction = 'output'
JOIN meta.pipeline_runs r ON r.run_id = i.run_id
WHERE i.direction = 'input';

-- Deployments, migrations and configuration changes: candidate root causes.
CREATE TABLE meta.change_log (
    change_id    text        PRIMARY KEY,
    kind         text        NOT NULL
                 CHECK (kind IN ('deploy', 'schema_migration', 'config_change', 'infra_change')),
    target       text        NOT NULL,   -- service, job or dataset that changed
    version      text,
    description  text        NOT NULL,
    author       text,
    occurred_at  timestamptz NOT NULL
);
CREATE INDEX ON meta.change_log (occurred_at);
CREATE INDEX ON meta.change_log (target, occurred_at);
