-- Confirmed periods and filters, cached results, conversations, reports and their reviews.

CREATE TABLE scopes (
    scope_id   VARCHAR PRIMARY KEY,
    run_id     VARCHAR NOT NULL,
    revision   INTEGER NOT NULL,
    scope_json VARCHAR NOT NULL,
    created_at TIMESTAMPTZ NOT NULL,
    UNIQUE (run_id, revision)
);

-- result_id is a hash of the run, metric version, periods, filters and grouping.
CREATE TABLE results (
    result_id   VARCHAR PRIMARY KEY,
    run_id      VARCHAR NOT NULL,
    result_json VARCHAR NOT NULL,
    created_at  TIMESTAMPTZ NOT NULL
);

-- A conversation belongs to one run, so another file or mapping always starts a new one.
CREATE TABLE answers (
    answer_id   VARCHAR PRIMARY KEY,
    run_id      VARCHAR NOT NULL,
    position    INTEGER NOT NULL,
    answer_json VARCHAR NOT NULL,
    created_at  TIMESTAMPTZ NOT NULL,
    UNIQUE (run_id, position)
);

-- run_id and scope_id are '' for a profile report made before any mapping.
CREATE TABLE reports (
    report_id             VARCHAR PRIMARY KEY,
    snapshot_id           VARCHAR NOT NULL,
    run_id                VARCHAR NOT NULL,
    scope_id              VARCHAR NOT NULL,
    revision              INTEGER NOT NULL,
    predecessor_report_id VARCHAR,
    basis_key             VARCHAR NOT NULL,
    report_json           VARCHAR NOT NULL,
    created_at            TIMESTAMPTZ NOT NULL,
    UNIQUE (snapshot_id, revision)
);

-- A decision is final. Changing a report means writing a new revision.
CREATE TABLE report_reviews (
    report_id  VARCHAR PRIMARY KEY,
    decision   VARCHAR NOT NULL CHECK (decision IN ('approved', 'returned')),
    reviewer   VARCHAR NOT NULL CHECK (reviewer <> ''),
    reason     VARCHAR NOT NULL,
    decided_at TIMESTAMPTZ NOT NULL,
    CHECK (decision = 'approved' OR reason <> '')
);

CREATE TABLE report_exports (
    export_id   VARCHAR PRIMARY KEY,
    report_id   VARCHAR NOT NULL,
    fingerprint VARCHAR NOT NULL,
    exported_at TIMESTAMPTZ NOT NULL
);
