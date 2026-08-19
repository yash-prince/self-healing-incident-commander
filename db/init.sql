CREATE TABLE logs (
    id          bigserial PRIMARY KEY,
    ts          timestamptz NOT NULL,
    service     text        NOT NULL,
    level       text        NOT NULL,
    event       text,
    message     text,
    method      text,
    path        text,
    status      int,
    latency_ms  real,
    raw         jsonb       NOT NULL
);
CREATE INDEX logs_ts_idx ON logs (ts);
CREATE INDEX logs_service_ts_idx ON logs (service, ts);

CREATE TABLE metrics (
    id              bigserial PRIMARY KEY,
    window_start    timestamptz NOT NULL,
    window_end      timestamptz NOT NULL,
    service         text        NOT NULL,
    request_count   int         NOT NULL,
    error_count     int         NOT NULL,
    error_rate      real        NOT NULL,
    latency_avg_ms  real,
    latency_p50_ms  real,
    latency_p95_ms  real,
    UNIQUE (window_start, service)
);
CREATE INDEX metrics_service_window_idx ON metrics (service, window_start);

CREATE TABLE ground_truth (
    fault_id            uuid PRIMARY KEY,
    type                text        NOT NULL,
    service             text        NOT NULL,
    file                text,
    expected_signature  text        NOT NULL,
    t_start             timestamptz NOT NULL,
    t_end               timestamptz
);
