## 2. ARCHITECTURE (authoritative)

```
┌──────────────── LAYER 0: SYNTHETIC ENVIRONMENT ─────────────────────────────┐
│ 3-4 FastAPI microservices in Docker (payment, orders, auth, gateway)        │
│ • payment runs 2-3 replicas behind nginx load balancer (iteration 2 OK)     │
│ • Traffic generator: variable rate (day/night curve + jitter)               │
│ • Logs (structured JSON) + metrics (10s aggregates) -> Postgres             │
│ • FAULT INJECTOR (chaos engineering):                                       │
│     infra faults: kill container, latency flag, CPU burn, net partition,    │
│                   break single replica                                      │
│     code faults:  apply pre-written bug patches (bad timeout, removed       │
│                   null-check, wrong dict key, flipped comparison...) to     │
│                   service repos, git commit, rebuild, redeploy              │
│     every injection recorded in ground_truth table:                         │
│     {fault_id, type, service, file?, expected_signature, t_start, t_end}    │
└───────────────────────────────┬──────────────────────────────────────────────┘
                                │ logs & metrics stream
┌───────────────────────────────▼──────────────────────────────────────────────┐
│ LAYER 1: TRADITIONAL ML (trained + evaluated, no LLMs)                       │
│ ① ANOMALY DETECTOR  — Isolation Forest baseline, LSTM-autoencoder upgrade.  │
│    Trained on clean-period metrics per service. Decides WHEN system acts.   │
│    Eval: precision/recall vs ground_truth fault windows + time-to-detect.   │
│ ② LOG RELEVANCE CLASSIFIER — TF-IDF+XGBoost baseline (DistilBERT optional). │
│    Ranks log lines for the Investigator. Labels derived from fault windows. │
│ ③ FILE-RELEVANCE PREDICTOR — IR-based fault localization.                   │
│    Input: error signature. Output: top-k likely buggy files.                │
│    Baseline: TF-IDF/BM25 retrieval over code. Trained model on              │
│    (signature -> file) pairs from fault injector. Eval: recall@k.           │
│ Each model's OUTPUT is an agent's INPUT => three real ML->agent handoffs.   │
└───────────────────────────────┬──────────────────────────────────────────────┘
                                │ incident event {service, score, window}
┌───────────────────────────────▼──────────────────────────────────────────────┐
│ LAYER 2: LANGGRAPH MULTI-AGENT (shared IncidentState, checkpointed)          │
│                                                                              │
│ TRIAGE -> INVESTIGATOR (cyclic ReAct loop: query logs/metrics via MCP,      │
│           hypothesize, loop until confident)                                 │
│        -> MITIGATOR (propose restart|rollback|drain_replica|scale)           │
│           -> interrupt(): HUMAN APPROVAL -> execute via actions-mcp          │
│        -> ROOT-CAUSE agent (map signature to code, uses predictor ③)        │
│        -> FIX agent (Reflexion-style loop: read predicted files via         │
│           repo-mcp -> edit -> run tests -> fail? retry <= N -> escalate)     │
│        -> SCRIBE (postmortem + opens PULL REQUEST for human review)          │
│                                                                              │
│ LANGCHAIN RAG: past postmortems + runbooks in vector store;                 │
│ Investigator retrieves similar past incidents. Postmortems feed back in     │
│ (flywheel). Stretch: embedding index over source files as zero-shot         │
│ fallback for predictor ③.                                                   │
└───────────────────────────────┬──────────────────────────────────────────────┘
                                │ ALL agent capabilities via MCP only
┌───────────────────────────────▼──────────────────────────────────────────────┐
│ LAYER 3: MCP SERVERS (built from scratch, one repo each or monorepo pkg)     │
│ • observability-mcp : query_logs, get_metrics, get_service_topology          │
│ • actions-mcp       : restart_service, rollback_deploy, scale_replicas,      │
│                       drain_replica                                          │
│ • repo-mcp          : read_file, list_files, apply_patch, run_tests,         │
│                       create_pr                                              │
│ • comms-mcp         : post_incident_update, create_ticket                    │
└───────────────────────────────┬──────────────────────────────────────────────┘
                                ▼
│ LAYER 4 (stretch): dashboard (live agent graph, incident timeline,          │
│ token/cost tracking) + TOON serialization for tabular metric/log payloads   │
│ sent to LLM (measure savings vs JSON — expected 40%+ on tabular data).      │
```

### End-to-end flow (canonical demo script)
1. `inject_fault --type bad_timeout --service payment` (edits payment/client.py,
   commits, redeploys)
2. Real TimeoutErrors appear; error_rate metric spikes
3. Detector ① fires incident event
4. Triage sets severity; Investigator loops over logs (ranked by ②) + metrics
   via observability-mcp, pulls similar past incidents via RAG -> diagnosis
5. Mitigator proposes rollback -> LangGraph interrupt() -> human approves ->
   actions-mcp executes -> service healthy (fixes NOW)
6. Predictor ③ maps signature -> payment/client.py; Fix agent reads only that,
   patches timeout, runs tests until green (fixes FOREVER)
7. Scribe writes postmortem + opens PR; postmortem embedded into vector store

