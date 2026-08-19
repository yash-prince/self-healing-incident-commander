# Self-Healing Incident Commander — Knowledge Transfer

This document captures every conceptual decision made while building this
project. Use it as a reference whenever you hit a doubt about how a piece
works, where a boundary is, or why something is written the way it is.

---

## 1. High-Level Architecture

```
Docker Compose stack: postgres + 4 FastAPI services + traffic gen + collector + nginx LB
                                ↓
                        service JSON logs
                                ↓
                        collector/collector.py
                                ↓ (10s aggregate windows)
                              Postgres
                                ↑
              commander/detector.py  ← polls every 10s, scores each window with IsolationForest
                                ↓  fires initial IncidentState when anomaly clears cooldown
              commander/graph.py  (compiled LangGraph StateGraph)
                                ↓
        Triage → Investigator (ReAct loop) → Mitigator → human_approval (interrupt)
                                                                ↓
                                                          approved / rejected
                                                              ↓         ↓
                                                      execute_action  escalate → END
                                                              ↓
                                                          root_cause
                                                              ↓  is_code_fault?
                                                       ┌──────┴──────┐
                                                      yes            no
                                                       ↓              ↓
                                                      fix            END
                                                       ↓  (Reflexion loop, N=3)
                                                ┌──────┴──────┐
                                            healed         escalated
                                                ↓              ↓
                                             scribe        escalate → END
                                                ↓
                                               END
```

Every agent tool call goes through MCP stdio subprocesses launched by
`commander/mcp_client.py`. There are four servers:

- **observability-mcp** — Postgres reads (logs ranked by trained classifier, metrics, topology)
- **actions-mcp** — `restart_service` (docker compose kill + up)
- **comms-mcp** — writes to `incident_updates` and `tickets` (stand-ins for chat/ticketing)
- **repo-mcp** — reads/patches files under `services/<name>/`, runs pytest, commits + rebuilds via `create_pr`

The commander is a **polling** system, not queue-driven. `commander.main`
starts the detector loop, which polls Postgres every `POLL_S=10` seconds
for new metric windows.

---

## 2. Core Concepts

### IncidentState

- **Type**: `TypedDict` — see `commander/state.py`
- **Lives**: One instance per incident, threaded through every graph
  node, checkpointed by `InMemorySaver()` so `interrupt()` in
  `human_approval` can pause/resume the run
- **Contains** (grouped by producer):
  - Detector — `incident_id`, `service`, `fired_at`, `anomaly_score`,
    `metrics_window`
  - Triage — `severity` (low/medium/high), `triage_rationale`
  - Investigator — `messages` (LangChain tool-calling history, uses
    `add_messages` reducer), `investigation_notes` (`operator.add`),
    `tool_calls_made` (`operator.add`), `investigation_iteration`,
    `investigation_confidence`, `diagnosis`, `evidence`
  - Mitigator + approval — `proposed_action`, `approval_status`
    (pending / approved / rejected), `approval_reason`
  - Execution — `action_result`
  - Root-Cause — `error_signature`, `candidate_files`, `is_code_fault`
  - Fix — `fix_attempts` (`operator.add`), `fix_iteration`, `fix_status`
    (pending / healed / escalated)
  - Scribe — `postmortem`, `postmortem_path`, `pr_result`
  - Terminal — `final_status` ∈ `{mitigated, healed, escalated, failed}`

- **Never** cast a pandas numpy scalar (e.g. `numpy.int64`,
  `numpy.float64`) into IncidentState fields — the LangGraph
  checkpointer serializes with msgpack, which rejects them. Cast to
  native Python `int`/`float`/`str` at the boundary (see the `window`
  dict in `commander/detector.py`).

### MCP Tools

- **Type**: `dict[str, langchain_core.tools.Tool]`, keyed by tool name
- **Built by** `commander/mcp_client.py`:
  ```python
  client = build_mcp_client()               # spawns 4 stdio subprocesses
  tools = await get_all_tools(client)       # → dict[str, Tool]
  ```
- **12 tools across 4 servers** (see `commander/graph.py::build_graph` for
  how they're bound):
  | Server | Tools |
  |---|---|
  | observability | `query_logs`, `get_metrics`, `get_service_topology` |
  | actions | `restart_service` |
  | comms | `post_incident_update`, `create_ticket` |
  | repo | `read_file`, `list_files`, `apply_patch`, `run_tests`, `revert_file`, `create_pr` |

- Also augmented with one **in-process** LangChain tool:
  `retrieve_similar_incidents` (from `commander/tools_rag.py`). This
  bypasses MCP because Chroma retrieval is single-threaded, low-latency,
  and doesn't need subprocess isolation. Rule (CLAUDE.md §5): agent tools
  go through MCP EXCEPT for RAG retrieval.

### MCP Result Wrapping — read this before writing any node

- Every MCP tool call returns a **list of content blocks** shaped
  `[{"type": "text", "text": "<json>"}]` — NOT the raw Python
  dict/list the server function returned.
- **Parse with** helpers from `commander/mcp_result.py`:
  - `parse_dict_result(raw)` — for tools declared as returning `dict`
  - `parse_list_result(raw)` — for tools declared as returning `list[dict]`
- Never `raw.get(...)` directly on an MCP result — you'll be reading the
  block wrapper, not the tool's return value.

### LangGraph StateGraph

- Built in `commander/graph.py::build_graph(tools)` — one function, one
  compiled `StateGraph`. Injects dependencies via `functools.partial`
  (no module-level globals in `nodes.py`).
- **Nodes** are plain async/sync functions in `nodes.py`. Each accepts
  `state` first and takes `tools` / `llm` as keyword-only params bound
  at graph-build time.
- **Edges** are either static (`g.add_edge(A, B)`) or conditional
  (`g.add_conditional_edges(from_node, routing_fn, {label: to_node})`).
- **Routing functions** are pure and named `route_after_<node>` — they
  inspect state and return a label from a fixed set. They live in
  `nodes.py` next to their node.
- **Checkpointing**: `InMemorySaver()`. Enables `interrupt()`. Loses
  state on process restart (fine for this project; not a hard
  requirement).

### RAG (Chroma) — The Postmortem Flywheel

- **Collection**: `incident_commander` in `rag/store/` (persisted).
- **Embeddings**: `ChromaDefaultEmbeddings` (LangChain wrapper around
  Chromadb's ONNX `all-MiniLM-L6-v2`, 79 MB, no torch).
- **Seeded** by `python -m rag.ingest` — pulls markdown from
  `rag/runbooks/` with `doc_type="runbook"`.
- **Grown** at runtime by `rag/ingest.py::ingest_postmortem` — Scribe
  calls this after every healed incident with `doc_type="postmortem"`.
- **Read** by:
  - Investigator (via the in-process tool `retrieve_similar_incidents`)
  - Dashboard "Postmortems / Runbooks" tab (via `store._collection.get`)

### The Three ML Models

| Model | Type | Trained by | Used by | Metric |
|---|---|---|---|---|
| ① Anomaly detector | IsolationForest per service | `ml/train/train_anomaly.py` | `commander/detector.py` (per-window scoring) | precision/recall + TTD |
| ② Log relevance | TF-IDF + XGBoost | `ml/train/train_log_relevance.py` | `mcp-servers/observability/server.py::query_logs` (result ranking) | precision/recall |
| ③ File relevance | TF-IDF (BM25-like) + camelCase tokenizer + embedding fallback | `ml/file_predictor/predictor.py::FileRelevancePredictor.index()` (in-process, at commander start) | `commander/nodes.py::root_cause` | recall@1/5/10 |

All three are trained on the closed-world synthetic dataset. Model
artifacts live in `ml/models/`. Eval scripts in `ml/eval/` and
`ml/file_predictor/eval.py`.

---

## 3. Modules Overview

### commander/

| File | Purpose |
|---|---|
| `main.py` | Entrypoint: `python -m commander.main`. Env preflight, then `asyncio.run(run_detector_loop())` |
| `detector.py` | Poll loop. Loads per-service IsolationForest models. Fetches new metric windows from Postgres, scores them, fires incidents (respecting cooldown + single-incident invariant), invokes the graph |
| `graph.py` | Builds the compiled StateGraph. Where every node + edge + tool-binding lives |
| `state.py` | `IncidentState` TypedDict + `build_initial_state()` factory |
| `nodes.py` | All 9 agent nodes + routing functions. Long file — one node per section |
| `prompts.py` | `TRIAGE_PROMPT`, `INVESTIGATOR_SYSTEM_PROMPT`, `MITIGATOR_PROMPT`, `FIX_PROMPT` |
| `config.py` | Env-var defaults + threshold constants (`CONFIDENCE_THRESHOLD`, `MAX_INVESTIGATION_ITERATIONS`, `MAX_FIX_ITERATIONS`, `POLL_S`, `COOLDOWN_S`) |
| `cli.py` | The invoke → interrupt → stdin-prompt → resume loop for one incident |
| `mcp_client.py` | Wires the 4 MCP subprocesses via `MultiServerMCPClient` |
| `mcp_result.py` | `parse_dict_result` / `parse_list_result` — text-block unwrap |
| `llm_utils.py` | `with_rate_limit_retry` — wraps LLM calls to survive Anthropic rate-limit errors |
| `tools_rag.py` | The one non-MCP tool: `retrieve_similar_incidents` |

### services/

Four FastAPI services, one directory each: `payment`, `orders`, `auth`,
`gateway`. Each has `app.py` + `Dockerfile` + `requirements.txt` +
`tests/`. `payment` runs 3 replicas behind `nginx` (see
`docker-compose.yml` and `nginx/payment-lb.conf`).

Every service ships a `/_chaos` endpoint used by the latency fault.
Every service also has `POST /health` (unlogged) and a request middleware
that writes structured JSON logs to `/var/log/app/<svc>.jsonl`.

### mcp-servers/

| Directory | Server | Tools | Notes |
|---|---|---|---|
| `observability/` | `observability` | 3 | Postgres reads, ranks logs via trained classifier |
| `actions/` | `actions` | 1 | `restart_service` only. Rollback / drain / scale intentionally NOT implemented |
| `comms/` | `comms` | 2 | Writes to `incident_updates` and `tickets` |
| `repo/` | `repo` | 6 | Service-scoped file R/W, pytest, git commit + docker rebuild |

The hyphen in `mcp-servers/` means it is NOT a Python package. Each
server prepends the repo root to `sys.path` at import time (see
`observability/server.py:10`) so `import ml.*` works.

### injector/

| File | Role |
|---|---|
| `__main__.py` | CLI: `python -m injector <cmd>` |
| `faults.py` | `CODE_PATCHES` dict (7 code faults), `run_kill`, `run_latency`, `run_code_fault`, `record_start/end`, `_docker_compose` helper |
| `taxonomy.md` | Fault taxonomy: infra faults (v0) + code faults (v1) + replica-related caveats |

### collector/

`collector.py` — tails `/var/log/app/*.jsonl`, parses each line, inserts
into `logs`, and every 10 seconds emits an aggregate row into `metrics`
(request_count, error_rate, latency percentiles). This is what powers
the detector.

### ml/

| Directory | Contents |
|---|---|
| `common/` | Feature engineering (`features_anomaly.py`, `features_logs.py`), DB helpers, dataset split |
| `train/` | `train_anomaly.py`, `train_log_relevance.py` |
| `eval/` | `eval_anomaly.py`, `eval_log_relevance.py`, reports/ |
| `file_predictor/` | `predictor.py` (TF-IDF + embedding fallback), `eval.py`, `eval_report.json` |
| `models/` | Trained artifacts (`anomaly/*.joblib`, `log_relevance/model.joblib`) |

### rag/

| File | Role |
|---|---|
| `retriever.py` | `get_store()` + `retrieve_similar(query, k)` — used by the Investigator tool |
| `ingest.py` | `main()` seeds runbooks; `ingest_postmortem()` called by Scribe |
| `embeddings.py` | `ChromaDefaultEmbeddings` — LangChain-compatible wrapper for chromadb's ONNX embedder |
| `runbooks/*.md` | Seed knowledge, ingested by `python -m rag.ingest` |
| `config.py` | `PERSIST_DIR`, `COLLECTION_NAME` |
| `store/` | The persisted Chroma DB (generated, not checked in) |

### dashboard/

`app.py` — 4-tab Streamlit dashboard (Recent Incidents, Timeline,
Architecture, Postmortems / Runbooks). Launched via
`.venv/bin/streamlit run dashboard/app.py`.

---

## 4. Graph Structure & Routing

### The compiled graph

```
                  START
                    ↓
                  triage
                    ↓
              investigator ←──────┐
                    │             │  loop (confidence < threshold AND iter < max)
                    ↓ (done)      │
                mitigator         │
                    ↓             │
              human_approval ─────┘  (only routes forward — investigator loop lives before it)
                    │
                approved / rejected
                    │
        ┌───────────┴───────────┐
        ↓                       ↓
   execute_action             escalate → END
        ↓
    root_cause
        │
     is_code_fault?
        │
    ┌───┴───┐
    ↓       ↓
   fix     END
    │  (Reflexion loop, N=3)
   fix_status:
   healed → scribe → END
   escalated → escalate → END
   pending → fix (loop)
```

### Routing conditions (from `nodes.py`)

- `route_after_investigator(state)`:
  - `investigation_confidence >= CONFIDENCE_THRESHOLD` → `"done"` (→ mitigator)
  - `investigation_iteration >= MAX_INVESTIGATION_ITERATIONS` → `"done"`
  - otherwise → `"loop"` (→ investigator)

- `route_after_approval(state)`:
  - `approval_status == "approved"` → `"execute"` (→ execute_action)
  - otherwise → `"escalate"`

- `route_after_root_cause(state)`:
  - `is_code_fault` truthy → `"fix"`
  - otherwise → `"done"` (→ END)

- `route_after_fix(state)`:
  - `fix_status == "healed"` → `"scribe"`
  - `fix_status == "escalated"` → `"escalate"`
  - otherwise → `"loop"` (→ fix, next iteration)

---

## 5. Nodes (agent-by-agent)

| Node | Sync/Async | LLM? | Tools it calls | Terminal? |
|---|---|---|---|---|
| `triage` | async | yes (structured output → `TriageDecision`) | none | no |
| `investigator` | async | yes (bind_tools + ReAct) | `query_logs`, `get_metrics`, `get_service_topology`, `retrieve_similar_incidents`, `submit_diagnosis` | no (loops) |
| `mitigator` | async | yes (structured output → `ProposedAction`, with retry + fallback) | none directly | no |
| `human_approval` | sync | no | none — calls `interrupt()` to hand control back to the CLI | no |
| `execute_action` | async | no | `restart_service`, `post_incident_update` | no |
| `root_cause` | sync | no — deterministic | none (uses `ml.file_predictor.predictor` in-process) | no |
| `fix` | async | yes (structured output → `FixProposal`) | `read_file`, `apply_patch`, `run_tests`, `revert_file` | no (loops) |
| `scribe` | async | no | `create_pr`, `post_incident_update` + `rag.ingest.ingest_postmortem` in-process | yes |
| `escalate` | async | no | `create_ticket` | yes |

### Investigator's tool loop

- One node call = one ReAct iteration.
- On iteration 0 it seeds `messages` with `INVESTIGATOR_SYSTEM_PROMPT` +
  the initial anomaly summary.
- The LLM is `bind_tools()`-ed with 4 investigative tools plus
  `submit_diagnosis` (a LangChain `@tool` used purely as a "done" signal).
- Every returned tool call is awaited and its stringified result appended
  as a `ToolMessage`. Notes summary + call log are appended to state.
- Loop exits when `submit_diagnosis` was called OR
  `investigation_iteration >= MAX_INVESTIGATION_ITERATIONS`.

### Fix's Reflexion loop

- Reads the top candidate file from Root-Cause via `read_file`.
- Passes current file content + all prior attempts (via `_summarize_attempt`)
  into `FIX_PROMPT`, asks LLM for `FixProposal` (`{target_path, before, after, reflection}`).
- Calls `apply_patch`. If that fails, records the attempt and returns
  (either loops or escalates based on iteration count).
- If patch succeeds, calls `run_tests`. On pass → `fix_status="healed"`,
  file is left patched. On fail → call `revert_file` so the next
  iteration starts from HEAD and the reflection has the failing test tail.

### Root-Cause's classifier

Two-signal decision (`nodes.py::CODE_FAULT_KEYWORDS`):

1. **Keyword hit** — diagnosis contains an exception-family word
   (`KeyError`, `AttributeError`, `TimeoutException`, etc.) or an explicit
   fault-type name (`bad_timeout`, `flipped_comparison`, ...) or the
   phrase `"code fault"` / `"code bug"` / `"unhandled exception"`.
2. **Mitigation failed** — `action_result.success == False` (restart
   didn't clear the anomaly; persistent post-restart failure is almost
   always code, not state).

Either signal alone flips `is_code_fault = True`. Predictor score is
NOT used as a classifier — it's only used to rank the candidate files.
Score alone doesn't cleanly separate code from infra (see the tests I
ran during development — code faults score 0.08–0.25, infra faults
score 0.18–0.21; overlap is too wide).

The candidate list is **scoped to the affected service's directory**
(fetched with `k=20`, filtered by `services/<service>/` prefix, top-5
kept). If the filter empties the list, we fall back to the global top-5
so Fix has something to attempt.

---

## 6. MCP Tool Reference

| Tool | Server | Signature | Returns | Callers |
|---|---|---|---|---|
| `query_logs` | observability | `(service, since_minutes=15, level=None, limit=50)` | `list[dict]` — rows ranked by trained log-relevance classifier | Investigator |
| `get_metrics` | observability | `(service, since_minutes=15)` | `list[dict]` — 10s aggregate windows | Investigator |
| `get_service_topology` | observability | `()` | `dict` — service call graph | Investigator |
| `restart_service` | actions | `(service)` | `dict` — success/output | `execute_action` |
| `post_incident_update` | comms | `(incident_id, message, channel="ops-chat")` | `dict` | `execute_action`, `scribe` |
| `create_ticket` | comms | `(incident_id, title, description)` | `dict` — ticket_id | `escalate` |
| `read_file` | repo | `(service, path)` | `dict` — content + exists | `fix` |
| `list_files` | repo | `(service, subdir=".")` | `dict` — recursive .py list minus `__pycache__` | (unused today, exposed for future agents) |
| `apply_patch` | repo | `(service, path, before, after)` | `dict` — success/output; refuses if `before` isn't a unique match | `fix` |
| `run_tests` | repo | `(service, test_filter=None)` | `dict` — exit_code, stdout/stderr tails, duration | `fix` |
| `revert_file` | repo | `(service, path)` | `dict` — success/output | `fix` (between iterations) |
| `create_pr` | repo | `(service, incident_id, title, description, files_changed)` | `dict` — pr_id, pr_url stub, commit_sha | `scribe` |

**Scoping rule** (repo-mcp): every path argument is resolved and its
canonical form must sit inside `services/<service>/`. A `path`
containing `../..` that escapes the service directory is refused with
`{"success": False, "error": ...}` — never followed.

---

## 7. Frame/Signal Types (LangGraph-side, not Pipecat)

Unlike a Pipecat-style pipeline, LangGraph doesn't shuttle frames. What
crosses between nodes is **state dict updates**. Each node returns a
partial dict; LangGraph merges it into the checkpoint using the state's
reducer functions (`add_messages` for `messages`, `operator.add` for
list-accumulator fields).

The only "signals" are:

| Signal | Where | Effect |
|---|---|---|
| `interrupt(payload)` (from `langgraph.types`) | `human_approval` node | Pauses execution and surfaces `payload` at the graph's `.ainvoke()` return under `__interrupt__` |
| `Command(resume=...)` | `commander/cli.py` | Resumes after `interrupt()` with the user's decision |
| `submit_diagnosis` tool call | Investigator | Not a real frame — a LangChain `@tool` used as a semantic "done" marker; the aggregator inspects `response.tool_calls` and treats it specially |

---

## 8. IncidentState Field Reference

| Field | Type | Written by | Read by |
|---|---|---|---|
| `incident_id` | str (uuid) | `build_initial_state` | everyone |
| `service` | str | `build_initial_state` | everyone |
| `fired_at` | str (ISO) | `build_initial_state` | postmortem |
| `anomaly_score` | float | `build_initial_state` | triage, investigator |
| `metrics_window` | dict | `build_initial_state` | triage |
| `severity` | Literal | `triage` | mitigator, scribe |
| `triage_rationale` | str | `triage` | scribe |
| `messages` | list, `add_messages` reducer | `investigator` | `investigator` (next iter) |
| `investigation_notes` | list[str], `operator.add` | `investigator` | scribe |
| `tool_calls_made` | list[dict], `operator.add` | `investigator` | scribe (for audit) |
| `investigation_iteration` | int | `investigator` | `route_after_investigator` |
| `investigation_confidence` | float | `investigator` | `route_after_investigator`, mitigator |
| `diagnosis` | str | `investigator` (via `submit_diagnosis` tool call) | mitigator, root_cause, fix, scribe |
| `evidence` | dict | (unused, reserved) | — |
| `proposed_action` | dict | `mitigator` | `human_approval`, `execute_action`, scribe |
| `approval_status` | Literal | `human_approval` | `route_after_approval` |
| `approval_reason` | str | `human_approval` | escalate |
| `action_result` | dict | `execute_action` | `root_cause`, scribe |
| `error_signature` | str | `root_cause` | scribe |
| `candidate_files` | list[dict] | `root_cause` | `fix` |
| `is_code_fault` | bool | `root_cause` | `route_after_root_cause` |
| `fix_attempts` | list[dict], `operator.add` | `fix` | scribe |
| `fix_iteration` | int | `fix` | `fix` (next iter), `route_after_fix` |
| `fix_status` | Literal | `fix` | `route_after_fix` |
| `postmortem` | str | `scribe` | (surfaced in graph return) |
| `postmortem_path` | str | `scribe` | (surfaced in graph return) |
| `pr_result` | dict | `scribe` | (surfaced in graph return) |
| `final_status` | Literal | `execute_action`, `scribe`, `escalate` | `commander/cli.py` (prints on exit) |

---

## 9. Identifiers in `commander/nodes.py` by Type

### Imports

| Name | Type |
|---|---|
| `Literal` | typing helper |
| `HumanMessage`, `SystemMessage`, `ToolMessage` | LangChain message classes |
| `tool` | LangChain decorator |
| `interrupt` | function (from `langgraph.types`) |
| `BaseModel`, `Field` | pydantic |
| `CONFIDENCE_THRESHOLD`, `MAX_INVESTIGATION_ITERATIONS`, `MAX_FIX_ITERATIONS` | int/float constants |
| `with_rate_limit_retry` | decorator/wrapper function |
| `parse_dict_result` | function |
| `FIX_PROMPT`, `INVESTIGATOR_SYSTEM_PROMPT`, `MITIGATOR_PROMPT`, `TRIAGE_PROMPT` | str constants (templates) |
| `IncidentState` | TypedDict class |
| `FileRelevancePredictor` | class |
| `ingest_postmortem` | function |

### Module-level

| Name | Type |
|---|---|
| `_PREDICTOR` | module-level cache (`FileRelevancePredictor \| None`) |
| `_get_predictor` | function (lazy-init, indexes once per process) |
| `CODE_FAULT_KEYWORDS` | tuple of lowercase strings |
| `TriageDecision`, `ProposedAction`, `FixProposal` | pydantic `BaseModel` subclasses (used for `with_structured_output`) |
| `submit_diagnosis` | LangChain `@tool`-decorated function — semantic "done" marker for Investigator |

### Nodes and routing functions

| Name | Type |
|---|---|
| `triage`, `investigator`, `mitigator`, `execute_action`, `fix`, `scribe`, `escalate` | async functions |
| `root_cause`, `human_approval`, `route_after_investigator`, `route_after_approval`, `route_after_root_cause`, `route_after_fix` | sync functions |
| `_summarize_attempt`, `_compose_postmortem` | private helper functions |

---

## 10. Critical Bug #1 — Injector revert crashes if Fix already committed

**Symptom**: `subprocess.CalledProcessError` from the injector's revert
`git commit` when the Fix agent successfully healed and committed the
identical restore before the fault window ended.

**Chain**:
```
Fix agent commits `timeout=2.0` restore via create_pr (real git commit)
    → injector's finally block wakes up
        → target.write_text(original)  # rewrites file with identical content
            → git add <file>  # nothing to stage (working tree matches HEAD)
                → git commit -m "revert: <fault>"  # exit 1: "nothing to commit"
                    → subprocess.run(..., check=True) raises
                        → ground_truth row's t_end never gets set
```

**Fix** (already applied): `injector/faults.py::run_code_fault` uses
`git commit --allow-empty` for the revert commit. Preserves the "every
fault has a paired revert entry in git log" invariant so downstream eval
scripts stay honest.

---

## 11. Critical Bug #2 — pandas → msgpack serialization

**Symptom**: LangGraph checkpointer raises when a graph state contains
`numpy.int64` / `numpy.float64` / `numpy.bool_` scalars.

**Where it bites**: `commander/detector.py` builds the initial
`metrics_window` dict from a `df.iloc[row]` — every column value is a
numpy scalar, not a Python native.

**Fix** (already applied): every field in the `window` dict is
explicitly cast at the boundary:
```python
"request_count": int(row["request_count"]),
"error_rate": float(row["error_rate"]),
"latency_avg_ms": float(row["latency_avg_ms"]) if pd.notna(row["latency_avg_ms"]) else None,
```

Same rule everywhere: **anything crossing pandas → IncidentState must
be a Python native.**

---

## 12. Critical Bug #3 — MCP tool result is a text-block list, not the raw return

**Symptom**: `AttributeError: 'list' object has no attribute 'get'` when
a node calls `result.get("success")` on the return of
`await tools["restart_service"].ainvoke(...)`.

**Why**: MCP tool responses over stdio come back wrapped as
`[{"type": "text", "text": "<json>"}]`. The LangChain adapter doesn't
unwrap this — you get the raw block list.

**Fix**: every MCP call is followed by `parse_dict_result(raw)` or
`parse_list_result(raw)` from `commander/mcp_result.py`. Never call
`.get`/`.items`/`.keys` on the raw return.

---

## 13. Critical Bug #4 — services collide in pytest

**Symptom**: `ImportError: cannot import module 'app'` or plain
weirdness when running `pytest` from the repo root.

**Why**: every service has its own `app.py`; when pytest collects from
the root it imports them all under the same module name and they
overwrite each other.

**Fix**: always run tests per-service:
```bash
cd services/payment && ../../.venv/bin/pytest
```
This is exactly what repo-mcp's `run_tests` tool does under the hood
(`subprocess.run([sys.executable, "-m", "pytest"], cwd=services/<name>/)`).

---

## 14. Critical Bug #5 — `bad_timeout` tests can't actually detect the bug

**Symptom**: Fix agent applies a good patch for `bad_timeout`, but the
"tests pass" signal fires regardless of whether the fix is correct.

**Why**: `services/payment/tests/test_payment.py` uses
`monkeypatch.setattr(app_module, "verify_token", fake_verify)` to bypass
the auth call entirely. The `timeout=0.001` bug lives inside
`verify_token`, so the mocked test never exercises the buggy code path.
`test_charge_succeeds` passes with the bug still injected.

**Implication for evaluating the Fix loop**: `bad_timeout` is a
false-positive-friendly fault. For the 3 other original code faults
(`flipped_comparison`, `wrong_dict_key`, `removed_null_check`) and the
3 new cross-service ones, existing tests DO exercise the buggy path and
correctly fail when the bug is active, so their "tests pass" signal is
real.

**Fix ideas** (deferred): add a fault-specific test in
`services/payment/tests/` that actually hits `verify_token` with a real
`httpx` client against a mocked auth server.

---

## 15. Critical Bug #6 — Streamlit 1.50+ vs FastAPI's starlette pin

**Symptom**: `ImportError: cannot import name 'DEFAULT_EXCLUDED_CONTENT_TYPES' from 'starlette.middleware.gzip'`
when running `streamlit run dashboard/app.py`.

**Why**: Streamlit ≥1.50 uses a starlette API symbol added in starlette
0.46+. FastAPI 0.115.6 pins `starlette==0.41.x`. The pin wins during
resolution.

**Fix**: `requirements-dev.txt` pins `streamlit>=1.28,<1.50`. If FastAPI
is ever bumped to a version with newer starlette, this pin can be widened.

---

## 16. Critical Bug #7 — Docker replicas + latency chaos

**Symptom**: `python -m injector latency --service payment --ms 5000` no
longer produces a clean p95 latency spike — instead about ⅓ of requests
are slow and ⅔ are normal.

**Why**: `payment` now runs 3 replicas behind nginx (Phase 6). The
injector's `POST /_chaos` request routes through nginx to ONE random
replica, so only 1 of 3 replicas gets the chaos flag.

**Fix ideas** (documented in `injector/taxonomy.md`, not fixed): iterate
over replica container names (`docker compose ps payment --format '{{.Name}}'`)
and POST /_chaos to each replica directly, bypassing nginx. Deferred
because the fault's degraded-but-visible signature is fine for the
current demo scope.

---

## 17. Design Decisions and Their Rationale

### Why polling instead of a queue

The detector polls Postgres every 10 s because the collector writes 10 s
aggregate windows anyway — anything more frequent would be redundant.
Simpler than adding a message bus, and the checkpointing story via
`InMemorySaver` is straightforward: one active incident at a time.

### Why single-incident-at-a-time

`commander/detector.py::run_detector_loop` sets `handling_incident=True`
before invoking the graph and rejects concurrent anomalies. Reason:
`human_approval` blocks on `input()` from stdin. Parallel incidents
would race for the same stdin. Real deployments would replace stdin
with a real approval channel and drop this restriction.

### Why in-process RAG (not MCP)

CLAUDE.md §5 says agent tools go through MCP EXCEPT for RAG. Reason:
Chroma retrieval is single-threaded, low-latency, and adding a
subprocess layer would add ~50 ms per call for zero isolation benefit
(embeddings load once). The rule is a scope-guard, not a religion.

### Why LangChain tools for RAG (not just calling `retrieve_similar` directly)

The Investigator binds a LIST of tools to the LLM via `bind_tools`.
Every tool needs a name + description + parameter schema. Wrapping
`retrieve_similar` in `@tool` gives it that shape and puts it on equal
footing with MCP tools in the LLM's tool-selection prompt.

### Why the Investigator prompt names both fault families

Root-Cause's `is_code_fault` heuristic keys off exception names and the
literal phrase "code fault" in the diagnosis. Before the prompt update,
Investigator was told only about infra faults, so its diagnosis never
mentioned code-fault language even for real code faults. Updating the
prompt to name both families (with example signatures) makes the
downstream classifier reliable.

### Why score-only classification doesn't work for `is_code_fault`

Tested empirically during development. Real Investigator diagnoses score:
- code faults: 0.08 – 0.25 top-1 similarity
- infra faults: 0.18 – 0.21 top-1 similarity

Overlap is too wide to threshold cleanly. Keyword matching, given the
updated prompt, is much more separable.

### Why `create_pr` commits + rebuilds (not just records)

Because the fault window from the injector is time-bounded (default
180 s), and we want the demo to visibly heal DURING that window — not
after the injector's own revert clears it. Committing + rebuilding
inside `create_pr` closes that gap.

### Why we scope repo-mcp to `services/<name>/`

Blast-radius principle from CLAUDE.md §5. The Fix agent should not be
able to edit `commander/`, `injector/`, or the compose file. All 7
current code faults live under `services/<name>/app.py`, so this
constraint doesn't limit function, only exposure.

### Why we DON'T rebuild the RAG store on every commander start

`FileRelevancePredictor` re-indexes on every start (< 100 ms) because
its corpus is 4 files. Chroma is loaded once per process. Both are
cached at module level.

### Why `deploy.replicas: 3` works without Docker Swarm

Docker Compose v2.20+ accepts `deploy.replicas` in non-swarm mode as
long as you also aren't using conflicting settings (no `container_name`,
no fixed host-port bindings on the replicated service). Our compose
config avoids both, and `docker compose up -d` correctly creates
`payment-1`, `payment-2`, `payment-3`.

### Why nginx uses a resolver + variable in `proxy_pass`

Docker's embedded DNS resolves a service name (`payment`) to one of the
replica IPs, round-robin, per DNS query. Nginx caches the first-resolved
IP for the lifetime of the config, so plain `proxy_pass http://payment:8000`
would pin all traffic to one replica. Using a variable
(`set $backend "payment:8000"; proxy_pass http://$backend;`) plus
`resolver 127.0.0.11 valid=5s` triggers per-request DNS resolution and
gives actual load balancing across replicas.

---

## 18. Mental Model (One Page)

```
┌────────────────────────────────────────────────────────────────────────┐
│  Docker stack: postgres + 4 services + traffic + collector + nginx    │
│  Every service writes structured JSON logs; collector aggregates      │
│  them into 10s metric windows in Postgres.                            │
└────────────────────────────────────────────────────────────────────────┘
                                    │
              polls every 10s       │
                                    ▼
┌────────────────────────────────────────────────────────────────────────┐
│  commander.detector — scores each new window with per-service         │
│  IsolationForest. Fires an IncidentState if anomalous AND out of      │
│  cooldown AND no other incident is being handled.                     │
└────────────────────────────────────────────────────────────────────────┘
                                    │
                                    ▼
┌────────────────────────────────────────────────────────────────────────┐
│  commander.graph (LangGraph StateGraph)                                │
│                                                                        │
│  Triage → Investigator (ReAct, up to 5 iters, calls query_logs /      │
│         get_metrics / retrieve_similar_incidents) → submit_diagnosis   │
│                                    ↓                                   │
│  Mitigator (proposes restart_service via structured output)            │
│                                    ↓                                   │
│  human_approval (interrupt → CLI prompts stdin → resume)              │
│                                    ↓                                   │
│  execute_action → root_cause → is_code_fault? ─── no ───→ END         │
│                                    │                                   │
│                                   yes                                  │
│                                    ↓                                   │
│  fix (Reflexion loop, N=3):                                            │
│    read_file → LLM proposes {before, after} → apply_patch →           │
│    run_tests → pass? healed. fail? revert_file, loop.                  │
│                                    ↓                                   │
│  scribe: compose postmortem markdown → ingest_postmortem into Chroma   │
│    → create_pr (git commit + docker rebuild + INSERT pull_requests)   │
│                                    ↓                                   │
│                                  END                                   │
└────────────────────────────────────────────────────────────────────────┘
                                    │
                                    ▼
┌────────────────────────────────────────────────────────────────────────┐
│  Side effects when the graph runs:                                     │
│    - incident_updates rows (from post_incident_update)                 │
│    - tickets rows (if escalated)                                       │
│    - pull_requests row + new git commit + rebuilt payment container    │
│      (if healed)                                                       │
│    - postmortem doc in Chroma (feeds Investigator next time)           │
└────────────────────────────────────────────────────────────────────────┘

All agent I/O goes through MCP: observability, actions, comms, repo.
Only exception: retrieve_similar_incidents (in-process LangChain @tool).
```

The four things that make this project non-obvious:

1. **The ML-agent handoffs are real**, not decorative. Detector ① decides
   *when* to run the graph. Log classifier ② decides *what order*
   Investigator sees log lines. File predictor ③ decides *which file*
   Fix reads first. Each is a trained model with its own eval; each
   plugs into a specific agent.

2. **Fix's success signal is `pytest` passing**. That's necessary but
   not sufficient for correctness — see bug #14. When adding new code
   faults, verify that at least one existing pytest fails with the bug
   active.

3. **create_pr is the only place git history changes during a demo**.
   Everything else (patch attempts, reverts) works on the working tree
   only. The injector's own commit/revert pair is separate.

4. **The Investigator prompt controls Root-Cause classification**. If
   you change it, re-verify that code-fault diagnoses still contain
   `is_code_fault` trigger keywords.
