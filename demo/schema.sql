CREATE TABLE IF NOT EXISTS devices (
    id text PRIMARY KEY,
    site text NOT NULL,
    name text NOT NULL,
    kind text NOT NULL,
    status text NOT NULL DEFAULT 'online'
        CHECK (status IN ('online', 'dark', 'fault', 'killed')),
    config jsonb NOT NULL DEFAULT '{}',
    last_seen timestamptz
);

CREATE TABLE IF NOT EXISTS readings (
    id text PRIMARY KEY,
    device_id text NOT NULL REFERENCES devices(id),
    metric text NOT NULL,
    value double precision NOT NULL,
    unit text NOT NULL,
    valid_time timestamptz NOT NULL,
    received_time timestamptz NOT NULL DEFAULT clock_timestamp(),
    run_id text
);
CREATE INDEX IF NOT EXISTS readings_device_time ON readings(device_id, valid_time DESC);

CREATE TABLE IF NOT EXISTS operator_actions (
    id text PRIMARY KEY,
    actor text NOT NULL,
    action text NOT NULL,
    target_id text,
    at timestamptz NOT NULL DEFAULT clock_timestamp(),
    payload jsonb NOT NULL DEFAULT '{}'
);

CREATE TABLE IF NOT EXISTS alerts (
    id text PRIMARY KEY,
    device_id text NOT NULL REFERENCES devices(id),
    kind text NOT NULL,
    detail text NOT NULL,
    raised_at timestamptz NOT NULL,
    state text NOT NULL DEFAULT 'open' CHECK (state IN ('open', 'acked', 'dismissed')),
    ack_by text,
    ack_at timestamptz
);

CREATE TABLE IF NOT EXISTS shadow_outbox (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    table_name text NOT NULL CHECK (table_name IN ('devices','readings','alerts','operator_actions')),
    record_id text NOT NULL,
    op_kind text NOT NULL CHECK (op_kind IN ('insert','update','delete')),
    event_kind text NOT NULL,
    after_state jsonb NOT NULL,
    caused_by text NOT NULL,
    evidence jsonb NOT NULL,
    confidence double precision NOT NULL CHECK (confidence BETWEEN 0 AND 1),
    valid_time timestamptz NOT NULL,
    captured_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    shadowed_seq bigint UNIQUE
);
CREATE INDEX IF NOT EXISTS shadow_pending ON shadow_outbox(id) WHERE shadowed_seq IS NULL;
CREATE INDEX IF NOT EXISTS shadow_record_history ON shadow_outbox(record_id, id DESC);
