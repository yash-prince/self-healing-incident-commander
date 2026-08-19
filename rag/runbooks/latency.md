# Runbook: latency

**Fault type**: `latency` (infra)

**Mechanism**: a fixed artificial delay (`latency_ms=N`) is set on the
victim service's `/_chaos` endpoint; its middleware sleeps N ms before
processing every subsequent request, until cleared.

**Expected signature**: latency_ms=N on every request; p95 latency spike;
504 downstream_error timeouts at callers if N is above their own timeout
(gateway's downstream timeout is 3.0s, internal auth-verify calls use 2.0s).

**Diagnostic checklist**:
1. Use `get_metrics` on the suspected service — look for `latency_p95_ms`
   rising sharply while `request_count` stays roughly normal (unlike
   `container_kill`, the service is still alive and still logging, just slow).
2. Small latency injections (well under 2-3s) may not trip any caller's
   timeout at all — don't rule this fault out just because callers show no
   downstream_error entries; a sustained `latency_p95_ms` rise on its own is
   sufficient evidence.
3. If the injected delay does exceed a caller's timeout, `query_logs` on
   callers will show `event=downstream_error` entries mentioning "timeout"
   and 504 statuses.

**Recommended mitigation**: `restart_service` (the only action available
this phase). Note this doesn't fix an externally-reapplied latency fault —
it's the correct response to a real production latency regression (e.g. a
hung connection pool), which restarting the process clears.
