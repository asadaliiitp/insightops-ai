-- Confirmed mappings, model traces, control sets, and runs with their checks and metrics.

CREATE TABLE model_traces (
    trace_id         VARCHAR PRIMARY KEY,
    snapshot_id      VARCHAR NOT NULL,
    purpose          VARCHAR NOT NULL,
    mode             VARCHAR NOT NULL CHECK (mode IN ('model', 'rules')),
    provider         VARCHAR,
    model            VARCHAR,
    latency_ms       BIGINT,
    fallback_reason  VARCHAR,
    -- The validated answer only. Prompts and rows are never stored.
    suggestions_json VARCHAR NOT NULL,
    created_at       TIMESTAMPTZ NOT NULL
);

CREATE TABLE mappings (
    mapping_id   VARCHAR PRIMARY KEY,
    snapshot_id  VARCHAR NOT NULL,
    revision     INTEGER NOT NULL,
    spec_json    VARCHAR NOT NULL,
    confirmed_at TIMESTAMPTZ NOT NULL,
    UNIQUE (snapshot_id, revision)
);

-- Once a dataset has a control set, every later run of that dataset must satisfy one.
CREATE TABLE control_sets (
    control_set_id       VARCHAR PRIMARY KEY,
    dataset_id           VARCHAR NOT NULL,
    revision             INTEGER NOT NULL,
    stores_filename      VARCHAR NOT NULL,
    stores_fingerprint   VARCHAR NOT NULL,
    controls_filename    VARCHAR NOT NULL,
    controls_fingerprint VARCHAR NOT NULL,
    roster_json          VARCHAR NOT NULL,
    created_at           TIMESTAMPTZ NOT NULL,
    UNIQUE (dataset_id, revision)
);

CREATE TABLE runs (
    run_id             VARCHAR PRIMARY KEY,
    snapshot_id        VARCHAR NOT NULL,
    mapping_id         VARCHAR NOT NULL,
    control_set_id     VARCHAR NOT NULL,
    policy_version     VARCHAR NOT NULL,
    metric_version     VARCHAR NOT NULL,
    period_key         VARCHAR NOT NULL,
    predecessor_run_id VARCHAR,
    -- Whether the work finished is separate from what the data showed.
    execution_state    VARCHAR NOT NULL CHECK (execution_state IN ('completed', 'failed')),
    status             VARCHAR,
    reason             VARCHAR NOT NULL,
    created_at         TIMESTAMPTZ NOT NULL,
    CHECK ((execution_state = 'completed') = (status IS NOT NULL)),
    UNIQUE (snapshot_id, mapping_id, control_set_id, policy_version, metric_version, period_key)
);

CREATE TABLE run_checks (
    run_id     VARCHAR NOT NULL,
    position   INTEGER NOT NULL,
    rule_id    VARCHAR NOT NULL,
    state      VARCHAR NOT NULL,
    check_json VARCHAR NOT NULL,
    PRIMARY KEY (run_id, rule_id)
);

CREATE TABLE run_metrics (
    run_id      VARCHAR NOT NULL,
    position    INTEGER NOT NULL,
    metric_id   VARCHAR NOT NULL,
    metric_json VARCHAR NOT NULL,
    PRIMARY KEY (run_id, metric_id)
);
