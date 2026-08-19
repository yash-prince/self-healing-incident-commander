"""Self-Healing Incident Commander — Streamlit dashboard.

Run: `.venv/bin/streamlit run dashboard/app.py`

Four tabs:
  1. Recent Incidents — ground_truth × incident_updates × pull_requests join
     (reuses scripts/mttr_report.py::load_incidents so numbers stay
     consistent with `python -m scripts.mttr_report`).
  2. Timeline — matplotlib error_rate + latency_p95 per service with
     fault windows shaded (same query pattern as scripts/plot_checkpoint.py).
  3. Architecture — LangGraph mermaid + MCP tool inventory.
  4. Postmortems / Runbooks — Chroma docs grouped by doc_type.
"""
import asyncio
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import pandas as pd
import psycopg
import streamlit as st

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))

from commander.graph import build_graph
from commander.mcp_client import build_mcp_client, get_all_tools
from rag.retriever import get_store
from scripts.mttr_report import MANUAL_BASELINE_MINUTES, load_incidents

DATABASE_URL = os.environ.get(
    "DATABASE_URL", "postgresql://incident:incident@localhost:5432/incidents")

st.set_page_config(page_title="Self-Healing Incident Commander",
                   page_icon="⚕", layout="wide")

st.title("Self-Healing Incident Commander")
st.caption("Live view over Postgres (`ground_truth`, `metrics`, `incident_updates`, "
           "`pull_requests`) + Chroma (`incident_commander` collection).")

tab_incidents, tab_timeline, tab_arch, tab_rag = st.tabs(
    ["Recent Incidents", "Timeline", "Architecture", "Postmortems / Runbooks"])


# ---------- Tab 1: Recent Incidents ----------

with tab_incidents:
    try:
        incidents = load_incidents()
    except psycopg.OperationalError as exc:
        st.error(f"Cannot connect to Postgres: {exc}")
        st.stop()

    if not incidents:
        st.info("No incidents in `ground_truth` yet. Inject a fault "
                "(`python -m injector code-fault --type bad_timeout --duration 180`) "
                "and run the commander to populate this view.")
    else:
        healed = [i for i in incidents if i.get("detect_to_heal_s") is not None]
        col1, col2, col3 = st.columns(3)
        col1.metric("Total incidents", len(incidents))
        col2.metric("Healed by agents", f"{len(healed)} ({len(healed) / len(incidents):.0%})")
        if healed:
            median_heal_min = sorted(i["detect_to_heal_s"] for i in healed)[len(healed) // 2] / 60
            col3.metric("Median agent MTTR",
                        f"{median_heal_min:.2f} min",
                        delta=f"−{MANUAL_BASELINE_MINUTES - median_heal_min:.1f} min vs {MANUAL_BASELINE_MINUTES:.0f}m manual",
                        delta_color="inverse")
        else:
            col3.metric("Median agent MTTR", "n/a",
                        help="Populates when the Scribe agent has opened a PR for a code fault.")

        rows = []
        for inc in incidents[:50]:
            rows.append({
                "when": inc["t_start"].strftime("%Y-%m-%d %H:%M:%S UTC"),
                "fault_type": inc["type"],
                "service": inc["service"],
                "detect→mitigate (min)": (round(inc["detect_to_mitigate_s"] / 60, 2)
                                          if inc["detect_to_mitigate_s"] else None),
                "detect→heal (min)": (round(inc["detect_to_heal_s"] / 60, 2)
                                      if inc["detect_to_heal_s"] else None),
                "healed?": "yes" if inc.get("detect_to_heal_s") else "no",
                "file": inc.get("file") or "",
            })
        st.dataframe(pd.DataFrame(rows), width="stretch", height=500)


# ---------- Tab 2: Timeline ----------

WINDOWS = {"last 30 min": 30, "last 2 h": 120, "last 24 h": 60 * 24, "all": None}

with tab_timeline:
    window_label = st.select_slider("Time window", options=list(WINDOWS),
                                    value="last 2 h")
    minutes = WINDOWS[window_label]

    where_metrics = ""
    where_faults = ""
    params: dict = {}
    if minutes is not None:
        where_metrics = "WHERE window_start > now() - (%(mins)s || ' minutes')::interval"
        where_faults = "WHERE t_start > now() - (%(mins)s || ' minutes')::interval"
        params = {"mins": minutes}

    with psycopg.connect(DATABASE_URL) as conn:
        metrics = conn.execute(
            f"""SELECT window_start, service, error_rate, latency_p95_ms
                FROM metrics {where_metrics} ORDER BY window_start""",
            params).fetchall()
        faults = conn.execute(
            f"""SELECT type, service, t_start, t_end FROM ground_truth
                {where_faults} ORDER BY t_start""", params).fetchall()

    if not metrics:
        st.info(f"No metrics in the {window_label} window.")
    else:
        services = sorted({m[1] for m in metrics})
        fig, (ax_err, ax_lat) = plt.subplots(2, 1, figsize=(14, 7), sharex=True)
        for svc in services:
            pts = [(m[0], m[2], m[3]) for m in metrics if m[1] == svc]
            ts = [p[0] for p in pts]
            ax_err.plot(ts, [p[1] for p in pts], label=svc, linewidth=1.2)
            ax_lat.plot(ts, [p[2] for p in pts], label=svc, linewidth=1.2)

        for ftype, fsvc, t_start, t_end in faults:
            t_end_eff = t_end or datetime.now(timezone.utc)
            for ax in (ax_err, ax_lat):
                ax.axvspan(t_start, t_end_eff, alpha=0.15, color="red")
            ax_err.text(t_start, ax_err.get_ylim()[1] * 0.95,
                        f"{ftype}\n({fsvc})", fontsize=8, va="top")

        ax_err.set_ylabel("error_rate (10s windows)")
        ax_err.legend(loc="upper right", fontsize=8)
        ax_lat.set_ylabel("latency p95 (ms)")
        ax_lat.set_xlabel("time (UTC)")
        fig.tight_layout()
        st.pyplot(fig)
        st.caption(f"{len(metrics)} metric points, {len(faults)} fault windows "
                   f"(shaded red).")


# ---------- Tab 3: Architecture ----------

@st.cache_resource
def _load_graph_artifacts():
    """One-shot: build the MCP client + compile the graph so we can render
    its mermaid + list the registered tools. Cached across reruns because
    launching the four MCP subprocesses each rerun is slow."""
    client = build_mcp_client()
    tools = asyncio.run(get_all_tools(client))
    graph = build_graph(tools)
    mermaid = graph.get_graph().draw_mermaid()
    return mermaid, sorted(tools.keys())


with tab_arch:
    st.subheader("LangGraph flow")
    try:
        mermaid, tool_names = _load_graph_artifacts()
    except Exception as exc:  # noqa: BLE001 — surface any startup failure
        st.error(f"Could not build the commander graph: {exc}")
        st.stop()

    # Streamlit renders mermaid fenced code blocks in markdown when
    # `unsafe_allow_html=True` and mermaid.js on the CDN is reachable;
    # otherwise the source falls through as readable text — still useful.
    st.markdown(f"```mermaid\n{mermaid}\n```")

    st.subheader("MCP tools registered")
    st.write(f"{len(tool_names)} tools across 4 servers "
             "(observability, actions, comms, repo):")
    st.code("\n".join(f"  - {n}" for n in tool_names), language="text")

    with st.expander("Show raw mermaid source"):
        st.text(mermaid)


# ---------- Tab 4: Postmortems / Runbooks ----------

with tab_rag:
    try:
        store = get_store()
        raw = store._collection.get(include=["documents", "metadatas"])
    except Exception as exc:  # noqa: BLE001
        st.error(f"Could not read the RAG collection: {exc}")
        st.stop()

    ids = raw.get("ids") or []
    docs = raw.get("documents") or []
    metas = raw.get("metadatas") or []

    if not ids:
        st.info("RAG collection is empty. Run `python -m rag.ingest` to seed "
                "runbooks; postmortems accrue automatically after each "
                "healed incident.")
    else:
        entries = list(zip(ids, docs, metas))
        postmortems = [e for e in entries
                       if (e[2] or {}).get("doc_type") == "postmortem"]
        runbooks = [e for e in entries
                    if (e[2] or {}).get("doc_type") == "runbook"]

        sub_post, sub_run = st.tabs(
            [f"Postmortems ({len(postmortems)})", f"Runbooks ({len(runbooks)})"])

        with sub_post:
            if not postmortems:
                st.caption("No postmortems yet. They're written by the Scribe "
                           "agent after a code-fault incident is healed.")
            for doc_id, doc, meta in postmortems:
                svc = (meta or {}).get("service") or "?"
                with st.expander(f"{doc_id}  —  service={svc}"):
                    st.markdown(doc)

        with sub_run:
            for doc_id, doc, meta in runbooks:
                ft = (meta or {}).get("fault_type") or "(general)"
                with st.expander(f"{doc_id}  —  fault_type={ft}"):
                    st.markdown(doc)
