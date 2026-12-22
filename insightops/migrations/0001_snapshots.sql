-- Uploaded files, versioned snapshots and their profiles.
-- Literal rows live in one generated table per snapshot, named rows_<snapshot_id>.

CREATE TABLE datasets (
    dataset_id VARCHAR PRIMARY KEY,
    name       VARCHAR NOT NULL,
    origin     VARCHAR NOT NULL CHECK (origin IN ('upload', 'demo')),
    created_at TIMESTAMPTZ NOT NULL
);

CREATE TABLE source_files (
    content_fingerprint VARCHAR PRIMARY KEY,
    file_type           VARCHAR NOT NULL CHECK (file_type IN ('csv', 'xlsx')),
    byte_size           BIGINT NOT NULL,
    stored_at           TIMESTAMPTZ NOT NULL
);

CREATE TABLE snapshots (
    snapshot_id             VARCHAR PRIMARY KEY,
    dataset_id              VARCHAR NOT NULL,
    content_fingerprint     VARCHAR NOT NULL,
    -- '' rather than NULL, because NULLs never conflict in a UNIQUE constraint.
    sheet_name              VARCHAR NOT NULL,
    control_fingerprint     VARCHAR NOT NULL DEFAULT '',
    original_filename       VARCHAR NOT NULL,
    revision                INTEGER NOT NULL,
    predecessor_snapshot_id VARCHAR,
    row_count               INTEGER NOT NULL,
    column_count            INTEGER NOT NULL,
    columns_json            VARCHAR NOT NULL,
    notices_json            VARCHAR NOT NULL,
    parser_version          VARCHAR NOT NULL,
    imported_at             TIMESTAMPTZ NOT NULL,
    UNIQUE (dataset_id, content_fingerprint, sheet_name, control_fingerprint),
    UNIQUE (dataset_id, revision)
);

CREATE TABLE profiles (
    snapshot_id     VARCHAR NOT NULL,
    profile_version VARCHAR NOT NULL,
    profile_json    VARCHAR NOT NULL,
    created_at      TIMESTAMPTZ NOT NULL,
    PRIMARY KEY (snapshot_id, profile_version)
);
