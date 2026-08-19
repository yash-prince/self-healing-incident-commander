# Runbook: container_kill

**Fault type**: `container_kill` (infra)

**Mechanism**: the victim service's container is killed
(`docker compose kill <service>`), then restored (`docker compose up -d
<service>`) once the fault clears.

**Expected signature**: request_count drops to 0; callers log
downstream_error "unreachable" and return 502; gateway error_rate spike.

**Diagnostic checklist**:
1. Use `get_metrics` on the suspected service — a `request_count` that drops
   to 0 (with `error_rate` staying at 0.0, since there's no traffic to
   measure errors against) is the tell for a dead container, not an
   overloaded one.
2. Use `get_service_topology` to find which services call the suspected
   victim, then `query_logs` on those callers for `event=downstream_error`
   entries mentioning "unreachable" and 502 statuses.
3. Confirm the victim's own `query_logs` shows no new lines at all during
   the window — a container that's dead can't log about its own death.

**Recommended mitigation**: `restart_service` (the only action available
this phase — a real `docker compose kill` + `up -d` restart clears the dead
container).
