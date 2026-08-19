# Fault Taxonomy

Chaos-engineering grounding (Basiri et al., IEEE Software 2016): each fault states a
steady-state hypothesis violation (expected signature) and a bounded blast radius.
Every injection is recorded in the `ground_truth` table:
`{fault_id, type, service, file?, expected_signature, t_start, t_end}`.

## v0 — infra faults (phase 1)

| type | class | mechanism | blast radius | expected signature |
|---|---|---|---|---|
| `container_kill` | infra | `docker compose kill <svc>`, restored via `up -d` after duration | one service down; callers degrade | victim's `request_count` -> 0; callers log `downstream_error` "unreachable" and return 502; gateway `error_rate` spike |
| `latency` | infra | POST `/_chaos {latency_ms: N}` to victim; middleware sleeps N ms per request | victim slow; callers time out if N > caller timeout | victim `latency_p95_ms` -> ~N; callers log `downstream_error` "timeout" and return 504 (gateway timeout 3s, internal auth calls 2s) |

## v1 — code faults (phase 4)

Mechanism: string-patch file → git commit → docker compose up -d --build → sleep → revert → commit → rebuild. Every fault has at least one existing pytest that fails while the fault is active, so the Fix agent's Reflexion loop has a real success signal.

| type | class | service | patch location | expected signature |
|---|---|---|---|---|
| `bad_timeout` | code | payment | `verify_token`: `timeout=2.0` → `timeout=0.001` | `httpx.TimeoutException calling auth`; 504 spike on payment |
| `flipped_comparison` | code | payment | `charge`: `amount <= 0` → `amount >= 0` | all positive amounts rejected with 400; 400 spike |
| `wrong_dict_key` | code | payment | `charge`: `PROCESSOR_CONFIG["timeout"]` → `PROCESSOR_CONFIG["ttl"]` | `KeyError: 'ttl'`; 500 spike on payment |
| `removed_null_check` | code | payment | `charge`: `idempotency_key.lower() if ... is not None else None` → `.lower()` direct | `AttributeError: 'NoneType' has no attribute 'lower'`; 500 spike |
| `orders_empty_check_flipped` | code | orders | `create_order`: `if not req.items:` → `if req.items:` | 400 on valid non-empty items lists; empty lists silently accepted |
| `gateway_status_check_flipped` | code | gateway | `api_checkout`: `if pay.status_code != 200:` → `if pay.status_code == 200:` | successful payment responses forwarded as final gateway response with no order created |
| `auth_verify_flipped` | code | auth | `verify`: `if not req.token.startswith("tok_")` → `if req.token.startswith("tok_")` | 401 on valid `tok_` tokens; malformed tokens accepted |

## Notes on payment replicas (phase 6)

`payment` now runs 3 replicas (`payment-1`, `payment-2`, `payment-3`) behind
`payment-lb` (nginx), exposed on host port 8001. This changes the effective
behavior of some faults:

- `container_kill` on payment: `docker compose kill payment` still kills
  every replica at once (compose treats replicas as one logical service), so
  the "total outage" signature is unchanged.
- `latency` on payment: the POST `/_chaos` request goes through nginx and
  hits ONE random replica, so the latency flag ends up set on 1 of 3. Expect
  a partial degradation (~1/3 of requests slow) rather than a full latency
  spike. Documented deviation from Phase 1 semantics — a fully-broadcast
  variant would require iterating replica containers directly.
- Code faults: `docker compose up -d --build payment` rebuilds the shared
  image and restarts all replicas, so patched behavior applies uniformly.

## planned (stretch)

| type | class | mechanism | expected signature |
|---|---|---|---|
| `cpu_burn` | infra | busy-loop thread via `/_chaos` | latency rise + throughput drop, no explicit errors |
| `net_partition` | infra | drop traffic between two services | one-directional downstream_errors |
| `replica_break` | infra | break 1 of N payment replicas via `docker kill <container>` | partial error rate (~1/N of requests); LB reroutes remaining ones |
