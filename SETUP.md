# Setup — After Unzipping

Complete instructions to get this project running on a fresh machine after
you unzip the archive. Assumes Linux (Ubuntu 22.04+ or Debian) with `sudo`
available for Docker install.

The steps are ordered — run them top to bottom, once, on the fresh machine.

---

## 0. Prerequisites (once per machine)

- **Docker Engine + Docker Compose v2** ([docker.com/get-started](https://www.docker.com/get-started/))
- **Git**
- **`uv`** — Python package + venv manager (single binary, no system Python needed):
  ```bash
  curl -LsSf https://astral.sh/uv/install.sh | sh
  # lands at ~/.local/bin/uv
  ```

You do **not** need to install Python 3.12 system-wide; `uv` fetches it.

---

## 1. Create the Python 3.12 virtualenv

From the repo root (the directory that contains this `SETUP.md`):

```bash
~/.local/bin/uv venv --python 3.12
# creates .venv/ next to this file
```

---

## 2. Install all Python dependencies

```bash
~/.local/bin/uv pip install --python .venv/bin/python -r requirements-dev.txt
```

This installs every dep the project uses: fastapi, uvicorn, httpx, psycopg,
scikit-learn, xgboost, pandas, matplotlib, langgraph, langchain,
langchain-anthropic, langchain-chroma, chromadb, mcp, langchain-mcp-adapters,
streamlit (pinned `<1.50` due to a starlette version pin from fastapi).

---

## 3. Environment variables

```bash
cp .env.example .env
# then edit .env and set ANTHROPIC_API_KEY=sk-ant-...
# get a key at https://console.anthropic.com/settings/keys
```

`ANTHROPIC_API_KEY` is the only var you must set. Everything else has
sensible defaults.

Whenever a subshell needs the env var (the commander, verification scripts):
```bash
set -a && source .env && set +a
```

---

## 4. Bring up the Docker stack

```bash
docker compose up -d --build
```

Launches:
- **postgres** (host `:5432`) with three schema files in `db/` applied on
  first-volume-init: `init.sql`, `init_comms.sql`, `init_repo.sql`
- **auth** (`:8003`), **orders** (`:8002`), **gateway** (`:8000`)
- **payment** — 3 replicas (`payment-1/2/3`), NO host port
- **payment-lb** — nginx front for payment (host `:8001`)
- **traffic** — day/night sinusoidal traffic generator
- **collector** — tails service JSON logs into Postgres

Wait ~30s for postgres to become healthy. Check:
```bash
docker compose ps
```

> **Note on Docker permissions.** If your user isn't in the `docker` group,
> use `sg docker -c "<command>"` instead of `docker <command>` — or add
> yourself to the group with `sudo usermod -aG docker $USER` and re-login.

---

## 5. Apply DB migrations (only needed if the postgres volume already existed)

Compose auto-applies `db/init*.sql` on the FIRST volume creation. If you
ever rebuild without deleting the volume, apply them manually:

```bash
.venv/bin/python -c "
import psycopg
c = psycopg.connect('postgresql://incident:incident@localhost:5432/incidents',
                    autocommit=True)
for f in ['db/init.sql', 'db/init_comms.sql', 'db/init_repo.sql']:
    c.execute(open(f).read())
    print(f'applied {f}')
"
```

Safe to re-run — every statement is `CREATE TABLE/INDEX IF NOT EXISTS`.

---

## 6. Seed the RAG store with runbooks

```bash
.venv/bin/python -m rag.ingest
# ingests 3 markdown runbooks into rag/store/ (Chroma, ONNX embeddings)
```

Postmortems accrue automatically after each healed incident.

---

## 7. (Optional) Retrain the ML models

Trained model artifacts (`ml/models/anomaly/*.joblib`,
`ml/models/log_relevance/model.joblib`) ship in the repo, so you can skip
this step. Only retrain if you regenerate the Phase 2 dataset:

```bash
.venv/bin/python -m ml.train.train_anomaly
.venv/bin/python -m ml.train.train_log_relevance
```

---

## Running the canonical Phase 5 self-healing demo

**Terminal 1 — commander (blocks, waits for approval prompts):**
```bash
set -a && source .env && set +a
.venv/bin/python -m commander.main
```

**Terminal 2 — inject a code fault:**
```bash
.venv/bin/python -m injector code-fault --type bad_timeout --duration 180
```

Expected flow:
1. Detector fires on payment anomaly.
2. Investigator queries logs + metrics via MCP, diagnoses.
3. Mitigator proposes `restart_service`; commander prompts approval in
   terminal 1 — type `y` + Enter.
4. Root-Cause runs predictor ③, emits `services/payment/app.py`.
5. Fix agent reads the file, proposes the reverse patch, `apply_patch` →
   `run_tests` → tests pass → healed.
6. Scribe writes a postmortem, ingests it into the RAG store, and calls
   `create_pr` — which `git commit`s the fix and rebuilds the payment
   image so the fault clears live.

**Terminal 3 — dashboard (optional):**
```bash
.venv/bin/streamlit run dashboard/app.py
# opens http://localhost:8501 — 4 tabs
```

---

## Testing

Per-service (the four `app.py` modules collide if pytest collects them
in one session):

```bash
cd services/payment && ../../.venv/bin/pytest
cd services/orders  && ../../.venv/bin/pytest
cd services/auth    && ../../.venv/bin/pytest
cd services/gateway && ../../.venv/bin/pytest
```

---

## Evaluation reports

```bash
.venv/bin/python -m ml.file_predictor.eval    # recall@1/5/10 for predictor ③
.venv/bin/python -m ml.eval.eval_anomaly      # anomaly detector ① precision/recall
.venv/bin/python -m ml.eval.eval_log_relevance  # log classifier ② precision/recall
.venv/bin/python -m scripts.mttr_report       # agent-driven MTTR vs manual baseline
```

---

## Fault injection cheat sheet

**Infra faults** (Phase 1):
```bash
.venv/bin/python -m injector kill    --service orders  --duration 60
.venv/bin/python -m injector latency --service payment --ms 5000 --duration 120
```

**Code faults** (Phase 4/5) — 7 types across 4 services:
```bash
.venv/bin/python -m injector code-fault --type bad_timeout                    --duration 180
.venv/bin/python -m injector code-fault --type flipped_comparison             --duration 180
.venv/bin/python -m injector code-fault --type wrong_dict_key                 --duration 180
.venv/bin/python -m injector code-fault --type removed_null_check             --duration 180
.venv/bin/python -m injector code-fault --type orders_empty_check_flipped     --duration 180
.venv/bin/python -m injector code-fault --type gateway_status_check_flipped   --duration 180
.venv/bin/python -m injector code-fault --type auth_verify_flipped            --duration 180
```

Each fault:
- edits the corresponding service's `app.py`
- `git add + commit`s the change (so it's a real code fault, not just a
  chaos flag)
- rebuilds that service's Docker image
- sleeps for `--duration` seconds
- reverts the file, `git commit --allow-empty` (allow-empty in case the
  Fix agent already committed the same restore during the fault window)
- rebuilds again

---

## First-time git setup + push (this is a fresh, no-history import)

```bash
git init
git config user.name  "yash-prince"
git config user.email "aryaprince132@gmail.com"
git add .
git commit -m "Self-healing incident commander (initial import)"

# Create an empty repo on GitHub (https://github.com/new) under yash-prince,
# then wire it up. HTTPS + Personal Access Token is the simplest auth:
git remote add origin https://github.com/yash-prince/<repo-name>.git
git push -u origin main
# When prompted: username=yash-prince, password=<your PAT>
```

Get a PAT at https://github.com/settings/tokens/new (scope: `repo`).
Revoke it afterwards if you're on a machine you don't fully control.

---

## Layout

See `README.md` "Layout" section for the full directory map and
`ARCHITECTURE.md` for the multi-agent design.
