# Dashboard

Streamlit UI over the commander's Postgres tables and Chroma RAG store.

## Launch

```bash
set -a && source .env && set +a   # for DATABASE_URL + ANTHROPIC_API_KEY
.venv/bin/streamlit run dashboard/app.py
```

Opens `http://localhost:8501`. Requires the docker-compose stack to be up
(Postgres must be reachable) and `rag/store/` populated
(`python -m rag.ingest` if empty).

## Tabs

1. **Recent Incidents** — joins `ground_truth × incident_updates ×
   pull_requests`, shows the same numbers as
   `python -m scripts.mttr_report` plus a MTTR-vs-manual-baseline delta.
2. **Timeline** — error_rate + latency_p95 per service with fault windows
   shaded red. Time-window slider: 30 min / 2 h / 24 h / all.
3. **Architecture** — `graph.get_graph().draw_mermaid()` rendered into a
   mermaid code fence, plus the full MCP tool inventory across the four
   servers. Mermaid.js on the CDN handles rendering in Streamlit 1.28+;
   older versions show the source (still readable).
4. **Postmortems / Runbooks** — every document in the Chroma
   `incident_commander` collection, grouped by `doc_type`, each in an
   `st.expander` with the full markdown.

## Deferred (not implemented here)

- **Token / cost tracking.** Would need an LLM callback wired into
  `commander/graph.py`'s `ChatAnthropic` and a new `llm_usage` Postgres
  table. Flagged as a Phase 6.5 followup.
- **Live-refresh via `st.autorefresh`** — page reload is enough for a
  demo. Add if watching becomes tedious.
- **Static PNG export of the LangGraph** via `draw_mermaid_png()` — needs
  a system graphviz install; keeping to text-based mermaid avoids the dep.
