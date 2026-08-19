# Self-Healing Incident Commander

An autonomous incident response system for a synthetic microservices environment:
traditional ML models detect anomalies and localize faults; a LangGraph multi-agent
pipeline investigates, mitigates (human-approved), repairs root-cause code via PR,
and writes postmortems. All agent tools exposed through MCP servers built from scratch.

See [ARCHITECTURE.md](ARCHITECTURE.md) for the full design and
[RESEARCH.md](RESEARCH.md) for the research grounding map.

## Status

- [x] **Phase 1 — Layer 0**: services, compose, traffic generator, collector,
      fault injector v0, ground_truth table
- [x] **Phase 2** — ML ① IsolationForest anomaly detector + ② TF-IDF/XGBoost
      log relevance classifier, evaluated against real fault windows
- [x] **Phase 3** — 3 MCP servers (observability, actions, comms) + LangGraph
      Triage → Investigator (ReAct) → Mitigator + human-approval interrupt
- [x] **Phase 4** — code-fault injection (git-commit + docker-rebuild) + ③
      TF-IDF file-relevance predictor with camelCase tokenization
- [x] **Phase 5** — repo-mcp (read_file, list_files, apply_patch, run_tests,
      revert_file, create_pr) + Root-Cause → Fix (Reflexion, N=3) → Scribe
      (postmortem + PR + RAG re-ingest) subgraph
- [x] **Phase 6 (stretch)** — 3 payment replicas behind nginx `payment-lb`;
      predictor ③ falls back to sentence-embedding retrieval when TF-IDF
      similarity is below threshold

## Quickstart

```bash
cp .env.example .env    # set ANTHROPIC_API_KEY
docker compose up -d --build          # postgres + 4 services (3x payment) + nginx LB + traffic + collector

# host-side tooling (injector CLI, plots, tests)
~/.local/bin/uv venv --python 3.12
.venv/bin/pip install -r requirements-dev.txt

# One-shot: apply migrations for new tables added in later phases
.venv/bin/python -c "
import psycopg; conn = psycopg.connect('postgresql://incident:incident@localhost:5432/incidents', autocommit=True)
for f in ['db/init_comms.sql', 'db/init_repo.sql']: conn.execute(open(f).read())
"

# Seed the RAG runbook store (postmortems accrue automatically on each incident)
.venv/bin/python -m rag.ingest

# Let traffic run a few minutes, then start the commander in one terminal:
set -a && source .env && set +a && .venv/bin/python -m commander.main

# In another terminal, inject a fault:
.venv/bin/python -m injector code-fault --type bad_timeout --duration 180
# → commander detects → diagnoses → asks approval → mitigates → root-causes →
#   fix agent patches → tests pass → PR opens → postmortem embedded → healed.

# Infra faults still work too:
.venv/bin/python -m injector latency --service payment --ms 5000 --duration 120
.venv/bin/python -m injector kill --service orders --duration 60
```

Host ports: gateway `8000`, payment-lb `8001` (nginx over 3 replicas), orders `8002`, auth `8003`, postgres `5432`.

## Layout

```
services/{payment,orders,auth,gateway}   FastAPI services (payment: 3 replicas)
nginx/payment-lb.conf                    per-request DNS resolver → replica LB
injector/                                fault taxonomy + CLI (writes ground_truth)
collector/                               tails JSON logs → Postgres logs + 10s metric aggregates
traffic/                                 day/night traffic generator
db/                                      schema (init.sql, init_comms.sql, init_repo.sql)
scripts/                                 checkpoint/eval plots
ml/anomaly, ml/log_relevance, ml/file_predictor   trained models + eval scripts
mcp-servers/{observability,actions,comms,repo}    stdio MCP servers
commander/                               LangGraph app (state, nodes, prompts, detector loop)
rag/                                     Chroma vector store, runbook + postmortem ingest
```

## Running tests

Run per service — the four `app.py` modules collide in a single pytest
session:

```bash
cd services/payment && ../../.venv/bin/pytest
```

Every code fault in `injector/faults.py::CODE_PATCHES` is designed so at
least one existing pytest fails while the fault is active — this is the
Fix agent's real success signal.

## Evaluations

```bash
.venv/bin/python -m ml.file_predictor.eval      # recall@1/5/10 for predictor ③
.venv/bin/python -m scripts.mttr_report         # agent-driven MTTR vs manual baseline
```

Additional eval scripts live in `ml/eval/` for the anomaly detector ① and
log classifier ②; see per-directory READMEs. The MTTR report populates as
the commander handles live incidents (`ground_truth` rows joined with
`incident_updates` + `pull_requests` timestamps) and compares against a
~30-minute manual baseline from DORA / Google SRE research.

## Related Work

Each component is grounded in a specific line of published work. See
[RESEARCH.md](RESEARCH.md) for the grounding map.

**Anomaly detection ①.** IsolationForest (Liu, Ting, Zhou, *ICDM 2008*)
serves as the per-service baseline detector — a well-known unsupervised
method that isolates anomalies via random-partition path length. Evaluation
follows the pitfalls surfaced in [*How Far Are We? — Deep Learning for
Log-Based Anomaly Detection*, arXiv:2202.04301](https://arxiv.org/abs/2202.04301)
(data grouping, class imbalance, time-to-detect). LSTM-autoencoder upgrade
is deferred (single-baseline scope).

**Log relevance classifier ②.** TF-IDF + XGBoost baseline in the tradition
of DeepLog (Du et al., *CCS 2017*). Labels are derived automatically from
`ground_truth` fault windows — no manual annotation. Precision/recall
measured on held-out incidents.

**File-relevance predictor ③.** IR-based fault localization following
BugLocator (Zhou et al., *ICSE 2012*) — TF-IDF cosine similarity over source
code with camelCase/snake_case-aware tokenization. Recall@k is the standard
metric from that literature; recall@1 = 100 % on the current 7-fault
taxonomy across 4 services. Sentence-embedding fallback (all-MiniLM-L6-v2
via ONNX) engages when TF-IDF similarity falls below 0.05, extending the
predictor to paraphrased or out-of-domain queries. Approach validated by
[*Agentless*, arXiv:2407.01489](https://arxiv.org/abs/2407.01489), which
argues that a localize-then-repair pipeline outperforms end-to-end coding
agents for real-world defects.

**Investigator (ReAct loop).** The Investigator alternates *reasoning* and
*acting* (querying logs/metrics via MCP, retrieving similar incidents from
RAG) until it submits a diagnosis, following [ReAct, arXiv:2210.03629](https://arxiv.org/abs/2210.03629).
Domain-specific instantiation borrows from Microsoft's LLM-RCA work
([arXiv:2403.04123](https://arxiv.org/abs/2403.04123)).

**Fix agent (Reflexion loop).** Bounded retry loop (N=3) where each failed
patch attempt feeds a *reflection* into the next iteration's prompt — the
Reflexion pattern from [Shinn et al., arXiv:2303.11366](https://arxiv.org/abs/2303.11366).
Combined with the predictor → fix split, this is the same architecture
Agentless validates for automated program repair.

**Multi-agent design.** Follows Anthropic's ["Building Effective Agents"](https://www.anthropic.com/research/building-effective-agents)
principle: minimal agents, workflows over autonomy. Six agents total —
Triage, Investigator, Mitigator, Root-Cause, Fix, Scribe — each with a
distinct tool set or loop, not merely different roles.

**Agent roles.** Modeled on Google's SRE incident-management protocol
([SRE Book, "Managing Incidents"](https://sre.google/sre-book/managing-incidents/)
+ [SRE Workbook, "Incident Response"](https://sre.google/workbook/incident-response/)),
including blameless-postmortem culture (Scribe writes one for every
resolved incident and re-ingests it as future context).

**Chaos engineering (fault injector).** Steady state, hypothesis, blast
radius (Basiri et al., IEEE Software 2016). Every injection records a
signature and time window in `ground_truth`, giving downstream ML
components ready-made labels.

**RAG over postmortems (flywheel).** Postmortems from Scribe are ingested
into the same Chroma collection the Investigator queries via
`retrieve_similar_incidents` — closing the learning loop. Active research
line tracked at [awesome-LLM-AIOps](https://github.com/Jun-jie-Huang/awesome-LLM-AIOps).

## Limitations

- **Environment-specific models.** Every trained model (①, ②, ③) is trained
  on this synthetic topology, traffic pattern, and fault taxonomy. They are
  not intended to transfer to real production environments — the value here
  is showing that the pipeline of *ML-detects → agents-act* works end-to-end
  under closed-world assumptions.
- **Small fault taxonomy.** 2 infra fault types (`container_kill`,
  `latency`) + 7 code fault types across 4 services (see
  `injector/taxonomy.md`). recall@k for predictor ③ is easy on 4 indexed
  files; the metric becomes more challenging as the codebase grows.
- **Synthetic traffic.** Sinusoidal day/night curve with jitter — not real
  user load. Anomaly detection may behave differently against heavier-tailed
  real traffic distributions.
- **Tests are the Fix agent's only success signal.** If existing pytest
  coverage doesn't exercise a code path, the Reflexion loop can't tell
  whether a patch actually fixes the bug — `bad_timeout` is the extant
  example (`verify_token` is monkeypatched in tests, hiding the timeout
  path). Adding integration tests that actually hit downstream services
  would tighten the signal.
- **Latency fault + replicas.** With `payment` scaled to 3 replicas behind
  nginx, POST `/_chaos` reaches one random replica, so latency injection
  degrades ~1/3 of requests instead of all of them. Documented deviation
  from Phase 1 semantics.
- **create_pr is a stub.** The PR is a row in the `pull_requests` table
  plus a real git commit + docker rebuild — there is no GitHub integration.
  Closed-world by design.
- **Single-incident-at-a-time.** The detector loop rejects concurrent
  anomalies while an incident is being handled. Parallelism across
  incidents is intentionally out of scope.
- **No production safety guardrails.** The Fix agent can commit to `main`
  directly during a fault window. In a real system this would sit behind
  merge queue, CI, and code review gates; here the fault-injector's own
  revert commit provides a natural rollback.
