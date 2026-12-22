-- Saved configurations, one job per configuration and business date, and its exceptions.

CREATE TABLE configurations (
    config_id   VARCHAR NOT NULL,
    revision    INTEGER NOT NULL,
    name        VARCHAR NOT NULL,
    config_json VARCHAR NOT NULL,
    saved_at    TIMESTAMPTZ NOT NULL,
    PRIMARY KEY (config_id, revision)
);

-- version grows with every finished attempt, so a late failure cannot undo newer work.
CREATE TABLE jobs (
    config_id          VARCHAR NOT NULL,
    business_date      DATE NOT NULL,
    config_revision    INTEGER NOT NULL,
    state              VARCHAR NOT NULL
        CHECK (state IN ('running', 'waiting', 'on_hold', 'failed', 'completed')),
    message            VARCHAR NOT NULL,
    next_step          VARCHAR NOT NULL,
    automatic_attempts INTEGER NOT NULL,
    retry_at           TIMESTAMPTZ,
    version            INTEGER NOT NULL,
    snapshot_id        VARCHAR,
    -- The mapping this job confirmed itself. An analyst's own mapping is never replaced.
    applied_mapping_id VARCHAR,
    run_id             VARCHAR,
    report_id          VARCHAR,
    updated_at         TIMESTAMPTZ NOT NULL,
    PRIMARY KEY (config_id, business_date)
);

CREATE TABLE job_attempts (
    attempt_id    VARCHAR PRIMARY KEY,
    config_id     VARCHAR NOT NULL,
    business_date DATE NOT NULL,
    trigger       VARCHAR NOT NULL CHECK (trigger IN ('manual', 'scheduled')),
    started_at    TIMESTAMPTZ NOT NULL,
    finished_at   TIMESTAMPTZ,
    outcome       VARCHAR
);

-- One row per problem and date, however often it is seen again.
CREATE TABLE job_exceptions (
    config_id     VARCHAR NOT NULL,
    business_date DATE NOT NULL,
    kind          VARCHAR NOT NULL,
    message       VARCHAR NOT NULL,
    next_step     VARCHAR NOT NULL,
    opened_at     TIMESTAMPTZ NOT NULL,
    resolved_at   TIMESTAMPTZ,
    PRIMARY KEY (config_id, business_date, kind)
);
