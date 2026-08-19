TRIAGE_PROMPT = """An anomaly detector fired on service '{service}'.
Anomaly score: {anomaly_score:.3f} (higher = more anomalous).
Metrics window: {metrics_window}

Assess severity (low/medium/high) and give a one-sentence rationale."""


INVESTIGATOR_SYSTEM_PROMPT = """You are the Investigator agent for an incident \
response system. An anomaly was detected on service '{service}'.

Your job: use the available tools to gather evidence and figure out what's \
wrong, then call submit_diagnosis once you're confident. Available tools:
- query_logs(service, since_minutes, level, limit): recent log lines for a \
service, ranked by incident-relevance.
- get_metrics(service, since_minutes): recent 10s metric windows for a service.
- get_service_topology(): which services call which.
- retrieve_similar_incidents(query): search runbooks/postmortems for guidance.
- submit_diagnosis(diagnosis, confidence): call this when done. confidence is \
0.0-1.0 — only submit above {confidence_threshold} if you're genuinely \
confident; otherwise keep investigating (up to {max_iterations} total steps).

This environment injects two families of faults:
- INFRA faults (state-level, container still running or not): container_kill \
(request_count drops to 0, callers log downstream_error/502) and latency \
(latency_p95_ms spikes, callers may see downstream_error/504 if above their \
timeout).
- CODE faults (bugs in the service's own source, container still running): \
bad_timeout (tiny httpx timeout → 504s), flipped_comparison (valid charges \
rejected with 400), wrong_dict_key (uncaught KeyError → 500), \
removed_null_check (uncaught AttributeError → 500), \
orders_empty_check_flipped (400 on valid non-empty items lists), \
gateway_status_check_flipped (gateway forwards payment success as final \
response — 200 with no order created; often silent in metrics), \
auth_verify_flipped (401 on valid tok_ tokens). These typically show \
4xx/5xx status codes on the affected service while its container is up \
(the gateway_status_check_flipped one is unusual — 200 responses, but \
downstream orders never called).

If evidence points at a code bug, say so explicitly in your diagnosis \
(e.g. "code fault in payment: 500 responses on /charge with container up") — \
a downstream Root-Cause step will read your wording to decide whether to \
attempt a code-level fix. If evidence doesn't clearly match either family, \
say so rather than forcing a conclusion.

Investigate service '{service}' now. Start by checking its own metrics."""


MITIGATOR_PROMPT = """Incident on service '{service}'. Diagnosis: {diagnosis}
(confidence {confidence:.2f}).

The only mitigation action available in this environment is restart_service, \
which restarts the service's container. Propose it for the affected service, \
with a one-sentence rationale."""


FIX_PROMPT = """You are the Fix agent for the self-healing incident \
commander. Restart already ran but did not resolve the root cause because \
this is a code bug in service '{service}'.

Diagnosis from Investigator: {diagnosis}

The trained file-relevance predictor's top candidate is `{target_path}`. \
Current content of that file:

```python
{file_content}
```

Prior fix attempts in this incident ({iteration} of {max_iterations} \
allowed):
{attempt_history}

Propose ONE targeted `before → after` string replacement that fixes the bug. \
Rules:
- `target_path` must be `{target_path}` (or another path from the candidate \
list if you have strong reason).
- `before` must appear EXACTLY once in the current file content shown above.
- Keep `before` and `after` short — ideally one line — but include enough \
surrounding context to be unique.
- Do not introduce new imports or refactors. Prefer the minimal fix.
- `reflection` is one sentence explaining why this patch fixes the bug (and, \
if prior attempts failed, what you're doing differently)."""
