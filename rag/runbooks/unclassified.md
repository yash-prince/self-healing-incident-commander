# Runbook: unclassified incident

Use this when the observed symptoms don't clearly match `container_kill`
(§container_kill.md) or `latency` (§latency.md) — e.g. errors without a
request_count drop or a latency spike, or errors concentrated on a subset of
requests rather than all of them.

**Diagnostic checklist**:
1. Check `get_metrics` for the affected service across a wider window
   (`since_minutes` beyond the default) — confirm whether `error_rate`,
   `request_count`, or `latency_p95_ms` moved, and by how much.
2. Check `get_service_topology` in both directions: is this service the
   root cause, or is it showing symptoms of a fault in a service it calls?
   A fault on `auth` produces real downstream_error noise at `gateway`,
   `payment`, and `orders` even though `auth` is the actual victim.
3. Use `query_logs` on the affected service (and, per the topology check,
   its callees) before concluding — don't diagnose from metrics alone.
4. Only 2 fault types are currently implemented in this environment
   (`container_kill`, `latency`) — several more are planned but not yet
   built (`cpu_burn`, `net_partition`, `replica_break`, and code-level faults
   like `bad_timeout`). If the signature doesn't match either implemented
   type, say so explicitly rather than forcing a diagnosis.

**Recommended mitigation**: `restart_service` (the only action available
this phase) is a reasonable default when the specific fault type is
unclear, since it's low-risk and resolves any hung/crashed process state
regardless of root cause.
