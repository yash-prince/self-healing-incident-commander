# MCP Servers

Four MCP servers, each a standalone stdio subprocess (no persistent
HTTP/ports, no extra docker-compose entries) — the commander launches all
four itself via `commander/mcp_client.py`'s `MultiServerMCPClient`.

- **observability** (`observability/server.py`): `query_logs`, `get_metrics`,
  `get_service_topology`. Reads Postgres directly (`DATABASE_URL` env var,
  same convention as `ml/common/db.py`). `query_logs` ranks results with the
  trained log-relevance classifier (`ml/models/log_relevance/model.joblib`)
  rather than returning plain chronological logs.
- **actions** (`actions/server.py`): `restart_service` only. `rollback_deploy`/
  `scale_replicas`/`drain_replica` are not implemented — no rollback or
  replica infrastructure exists yet in this project (see `CLAUDE.md`'s build
  order; replicas are an explicit Phase 6 stretch item).
- **comms** (`comms/server.py`): `post_incident_update`, `create_ticket`.
  Both write to Postgres (`incident_updates`, `tickets` — schema in
  `db/init_comms.sql`), standing in for a real chat/ticketing integration.
- **repo** (`repo/server.py`): `read_file`, `list_files`, `apply_patch`,
  `run_tests`, `create_pr`. All tools scoped to `services/<name>/` via a
  fixed service allowlist plus a `resolve()`+`relative_to()` boundary check
  — a `path` argument that escapes the service directory (e.g. `../..`) is
  refused as an error dict, never followed. `create_pr` commits, rebuilds
  the service container via `docker compose up -d --build`, and records a
  stub PR row in `pull_requests` (schema in `db/init_repo.sql`).

## Running a server standalone (smoke test)

```bash
.venv/bin/python mcp-servers/observability/server.py
```
This starts the server on stdio and blocks — it's meant to be launched by an
MCP client (like `commander/mcp_client.py`), not run interactively, but this
confirms it starts cleanly and its tools are registered before wiring it into
the commander.

## Applying `db/init_comms.sql` and `db/init_repo.sql` to an existing database

`docker-compose.yml`'s Postgres volume mounts the whole `db/` directory, so a
**brand-new** volume picks up all `init*.sql` files automatically. Postgres
only runs `docker-entrypoint-initdb.d` scripts once, on first volume creation
— an **existing** volume (e.g. one already holding real Phase 1/2 data) will
not pick up newly-added migrations. Apply them directly instead:

```bash
.venv/bin/python -c "
import psycopg
conn = psycopg.connect('postgresql://incident:incident@localhost:5432/incidents', autocommit=True)
for f in ['db/init_comms.sql', 'db/init_repo.sql']:
    conn.execute(open(f).read())
    print(f'applied {f}')
"
```
Safe to re-run — every statement is `CREATE TABLE/INDEX IF NOT EXISTS`.
