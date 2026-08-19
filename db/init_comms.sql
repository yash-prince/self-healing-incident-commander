-- comms-mcp tables. Applied via direct migration against the live DB
-- (not via docker-entrypoint-initdb.d recreation) to avoid wiping the
-- existing Phase 1/2 dataset. See mcp-servers/README.md.

CREATE TABLE IF NOT EXISTS incident_updates (
    id          bigserial PRIMARY KEY,
    incident_id text        NOT NULL,
    ts          timestamptz NOT NULL DEFAULT now(),
    channel     text        NOT NULL,
    message     text        NOT NULL
);
CREATE INDEX IF NOT EXISTS incident_updates_incident_idx ON incident_updates (incident_id);

CREATE TABLE IF NOT EXISTS tickets (
    ticket_id   uuid PRIMARY KEY,
    incident_id text        NOT NULL,
    title       text        NOT NULL,
    description text        NOT NULL,
    status      text        NOT NULL DEFAULT 'open',
    created_at  timestamptz NOT NULL DEFAULT now()
);
