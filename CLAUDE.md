# SELF-HEALING INCIDENT COMMANDER — PROJECT SPEC

> Purpose of this file: single source of truth for architecture, research grounding,
> build order, and conventions. Claude Code: read this fully before any task.
> Owner: Prince (github.com/yash-prince). Goal: research-grounded portfolio project
> demonstrating ML + LangChain + LangGraph + MCP + multi-agent, med-hard difficulty.

---

## 1. ONE-LINE PITCH

An autonomous incident response system for a synthetic microservices environment:
traditional ML models detect anomalies and localize faults; a LangGraph multi-agent
pipeline investigates, mitigates (human-approved), repairs the root-cause code via
PR, and writes postmortems. All tools exposed through MCP servers built from scratch.

---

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
│ token/cost tracking).                                                       │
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

---

## 3. RESEARCH GROUNDING MAP (no blind features)

Every component must cite its lineage in README "Related Work". Verify arXiv IDs
by title search before citing.

| Component | Grounding | Reference |
|---|---|---|
| Anomaly detector ① | Isolation Forest (Liu, Ting, Zhou, ICDM 2008); LSTM-AE from log-anomaly literature | Survey: arxiv.org/abs/2207.03820 |
| Eval methodology for ① | Evaluation pitfalls: data grouping, class imbalance, early detection | "How Far Are We?": arxiv.org/abs/2202.04301 |
| Log classifier ② | DeepLog (Du et al., CCS 2017) for sequence modeling; TF-IDF baseline standard in same literature | search "DeepLog CCS 2017" |
| File predictor ③ | IR-based fault localization; BugLocator (Zhou et al., ICSE 2012) canonical baseline; LLM-enhanced IRFL | arxiv.org/pdf/2412.03754 |
| Investigator loop | ReAct (Yao et al., 2022, arXiv 2210.03629); domain instantiation: Microsoft LLM-RCA agents | arxiv.org/abs/2403.04123 |
| Fix agent loop | Reflexion (Shinn et al., 2023, arXiv 2303.11366); Agentless localize-then-repair pipeline (arXiv 2407.01489) validates predictor->fix split | verify by title |
| Multi-agent design (6 agents, no org-chart roles) | Anthropic "Building Effective Agents" — minimal-agent principle, workflows vs agents | anthropic.com/research/building-effective-agents |
| Agent roles | Google SRE incident management protocol (Incident Commander, roles, blameless postmortems) | sre.google/sre-book/managing-incidents/ + sre.google/workbook/incident-response/ |
| Fault injector | Chaos engineering: steady state, hypothesis, blast radius (Basiri et al., IEEE Software 2016) | + cloud.google.com/blog/products/devops-sre/getting-started-with-chaos-engineering |
| RAG over postmortems | Active research line: RAG-based incident resolution | index: github.com/Jun-jie-Huang/awesome-LLM-AIOps |

### Research rules
- BASELINE BEFORE FANCY: implement + report the simple published baseline first
  (Isolation Forest before LSTM-AE; TF-IDF before neural; BM25 before trained ③).
- Metrics defined BEFORE building each model:
  ① precision/recall on fault windows + time-to-detect
  ② precision/recall on incident-relevant log lines
  ③ recall@k (k=5,10) on held-out faults
  system: MTTR with agents vs manual baseline
- README must include Related Work section AND Limitations section
  (environment-specific models, small fault taxonomy, synthetic traffic).
- Fault library documented as a formal fault taxonomy table (infra vs code,
  expected signature each).

---

## 4. BUILD ORDER (checkpoints = complete demoable states; do NOT reorder)

1. **Layer 0**: services + compose + traffic generator + log/metric collector
   + fault injector v0 (container kill, latency flag) + ground_truth table.
   CHECKPOINT: plot of error_rate over time with 2 injected faults visible.
2. **ML ① + ②** with full evaluation vs ground truth.
3. **MCP servers (observability, actions, comms)** + Triage/Investigator/
   Mitigator LangGraph loop with interrupt() approval.
   CHECKPOINT: complete incident commander (detect -> diagnose -> approve ->
   mitigate) — project is presentable from here even if nothing else ships.
4. **Code-fault injection + predictor ③** (baseline BM25 first, then trained).
5. **repo-mcp + Fix agent + PR flow + Scribe.**
   CHECKPOINT: self-healing demo end-to-end.
6. **Stretch**: dashboard, replicas/load balancer if not done,
   embedding fallback for ③.

---

## 5. CONVENTIONS & CONSTRAINTS (Claude Code: enforce these)

- Python 3.11+, FastAPI, minimal clean code, no unnecessary abstractions
  (owner preference: no speculative interfaces/factories; small functions).
- LangGraph for orchestration; LangChain only for RAG/embedding pipeline.
- ALL agent tool access goes through MCP — agents never import service code
  or hit Postgres directly.
- Anthropic API for agents (ChatAnthropic via langchain-anthropic). Prompts
  concise (hallucination-risk preference); use count_tokens() for any token
  measurement (not tiktoken).
- Postgres (or Supabase local) for logs/metrics/ground_truth; single compose file.
- Every ML experiment reproducible: seed, config file, eval script committed.
- Secrets via .env, never committed.
- Tests: pytest; each service has its own tests dir (Fix agent runs them).
- Single git repo for the whole project (no nested/embedded repos per service).
  The Fix agent's repo-mcp scopes reads/patches/PRs to `services/<name>/` —
  it doesn't need a separate repo per service to touch only one service's files.
- Monorepo layout:
  /services/{payment,orders,auth,gateway}
  /injector          fault taxonomy + patches + CLI
  /ml                ①②③: train/, eval/, models/
  /mcp-servers/{observability,actions,repo,comms}
  /commander         LangGraph app (state, nodes, edges, prompts)
  /rag               vector store, ingestion, runbooks/
  /dashboard         (stretch)
  ARCHITECTURE.md    (this file's section 2)
  RESEARCH.md        (this file's section 3)
- IncidentState (LangGraph shared state) is the first thing to design in
  phase 3 — do not write agent nodes before the state schema is agreed.

## 6. SCOPE GUARDS (anti-scope-creep — refuse politely and cite this section)

- NO general "fix any GitHub repo" mode. Closed world only. Embedding-retrieval
  fallback for unseen code is a stretch item, one feature, not a pivot.
- NO arbitrary feature development by Fix agent — bug fixes for detected
  incidents only ("fixed" == failing signal clears + tests pass).
- NO additional agents beyond the six without a structural justification
  (different tools, loop, or parallelism — not a job title).
- NO Kubernetes; Docker Compose is sufficient.
- NO real/company data anywhere. All data generated by Layer 0.

---

## 7. LOCAL ENVIRONMENT NOTES (added during build)

- System python is 3.10; use the uv-managed Python 3.12 instead:
  `~/.local/bin/uv` (venv at `.venv/`, created with `uv venv --python 3.12`).
- Docker + Compose must be installed system-wide (needs sudo).
- Run tests per service (`cd services/<name> && pytest`) — the four `app.py`
  modules collide if pytest collects them in one session.
- Ports on host: gateway 8000, payment 8001, orders 8002, auth 8003,
  postgres 5432. `/_chaos` endpoint on each service is the latency-fault hook.
