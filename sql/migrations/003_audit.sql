CREATE TABLE IF NOT EXISTS audit.pipeline_runs (
    run_id uuid PRIMARY KEY,
    dataset_selection text NOT NULL CHECK (dataset_selection IN ('weather', 'tourism', 'bookings', 'all')),
    reporting_year integer NOT NULL CHECK (reporting_year BETWEEN 1 AND 9999),
    started_at timestamptz NOT NULL,
    completed_at timestamptz,
    status text NOT NULL CHECK (status IN ('RUNNING', 'SUCCESS', 'FAILED')),
    row_counts jsonb NOT NULL DEFAULT '{}'::jsonb,
    error_message text,
    CHECK ((status = 'RUNNING') = (completed_at IS NULL))
);

CREATE TABLE IF NOT EXISTS audit.partition_loads (
    load_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    run_id uuid NOT NULL REFERENCES audit.pipeline_runs (run_id),
    dataset text NOT NULL CHECK (dataset IN ('weather', 'tourism', 'bookings')),
    partition_key text NOT NULL,
    source_sha256 text CHECK (source_sha256 ~ '^[0-9a-f]{64}$'),
    records_loaded bigint NOT NULL CHECK (records_loaded >= 0),
    completed_at timestamptz NOT NULL,
    status text NOT NULL CHECK (status IN ('SUCCESS', 'SKIPPED', 'FAILED')),
    error_message text,
    UNIQUE (run_id, dataset, partition_key),
    CHECK (status = 'FAILED' OR source_sha256 IS NOT NULL),
    CHECK (status = 'SUCCESS' OR records_loaded = 0)
);

CREATE INDEX IF NOT EXISTS partition_loads_latest_success_idx
    ON audit.partition_loads (dataset, partition_key, load_id DESC)
    WHERE status = 'SUCCESS';

CREATE TABLE IF NOT EXISTS audit.data_quality_reports (
    run_id uuid NOT NULL REFERENCES audit.pipeline_runs (run_id),
    year integer NOT NULL CHECK (year BETWEEN 1 AND 9999),
    month integer NOT NULL CHECK (month BETWEEN 1 AND 12),
    validation_status text NOT NULL CHECK (validation_status IN ('PASS', 'WARNING')),
    source_file text NOT NULL,
    source_sha256 text NOT NULL CHECK (source_sha256 ~ '^[0-9a-f]{64}$'),
    document json NOT NULL CHECK (json_typeof(document) = 'object'),
    loaded_at timestamptz NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (run_id, year, month)
);

CREATE TABLE IF NOT EXISTS audit.booking_dataset_metadata (
    run_id uuid NOT NULL REFERENCES audit.pipeline_runs (run_id),
    year integer NOT NULL CHECK (year BETWEEN 1 AND 9999),
    record_count bigint NOT NULL CHECK (record_count >= 0),
    source_file text NOT NULL,
    source_sha256 text NOT NULL CHECK (source_sha256 ~ '^[0-9a-f]{64}$'),
    document json NOT NULL CHECK (json_typeof(document) = 'object'),
    loaded_at timestamptz NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (run_id, year)
);
