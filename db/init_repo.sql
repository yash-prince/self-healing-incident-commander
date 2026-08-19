CREATE TABLE IF NOT EXISTS pull_requests (
    pr_id         uuid PRIMARY KEY,
    incident_id   text        NOT NULL,
    service       text        NOT NULL,
    title         text        NOT NULL,
    description   text        NOT NULL,
    files_changed jsonb       NOT NULL,
    commit_sha    text,
    status        text        NOT NULL DEFAULT 'open',
    created_at    timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS pull_requests_incident_idx ON pull_requests (incident_id);
