"""observability-mcp: query_logs, get_metrics, get_service_topology.

Run standalone for a smoke test: python mcp-servers/observability/server.py
Launched as a stdio subprocess by commander/mcp_client.py in normal use.
"""
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))  # repo root, for `import ml.*`

import joblib
import pandas as pd
import psycopg
from mcp.server.fastmcp import FastMCP

from ml.common.features_logs import build_log_features
from ml.config import MODELS_DIR

DATABASE_URL = os.environ.get(
    "DATABASE_URL", "postgresql://incident:incident@localhost:5432/incidents")

mcp = FastMCP("observability")
_log_bundle = joblib.load(os.path.join(MODELS_DIR, "log_relevance", "model.joblib"))


def get_connection() -> psycopg.Connection:
    return psycopg.connect(DATABASE_URL)


@mcp.tool()
def query_logs(service: str, since_minutes: int = 15, level: str | None = None,
               limit: int = 50) -> list[dict]:
    """Recent log lines for `service`, ranked by the trained log-relevance
    classifier's incident-relevance probability (highest first) — not just
    recency. Optionally filter to a single `level` (e.g. "ERROR")."""
    query = """SELECT ts, service, level, event, message, method, path, status, latency_ms
               FROM logs
               WHERE service = %(service)s AND ts > now() - (%(since_minutes)s || ' minutes')::interval"""
    params = {"service": service, "since_minutes": since_minutes}
    if level:
        query += " AND level = %(level)s"
        params["level"] = level
    query += " ORDER BY ts DESC LIMIT %(limit)s"
    params["limit"] = limit

    with get_connection() as conn:
        df = pd.read_sql(query, conn, params=params)
    if df.empty:
        return []

    X = build_log_features(df, _log_bundle["tfidf"], _log_bundle["onehot"])
    df["relevance"] = _log_bundle["model"].predict_proba(X)[:, 1]
    df = df.sort_values("relevance", ascending=False)
    df["ts"] = df["ts"].astype(str)
    return df.astype(object).where(df.notna(), None).to_dict("records")


@mcp.tool()
def get_metrics(service: str, since_minutes: int = 15) -> list[dict]:
    """10-second metric aggregate windows for `service` over the recent period."""
    query = """SELECT window_start, window_end, request_count, error_count, error_rate,
                      latency_avg_ms, latency_p50_ms, latency_p95_ms
               FROM metrics
               WHERE service = %(service)s
                 AND window_start > now() - (%(since_minutes)s || ' minutes')::interval
               ORDER BY window_start"""
    with get_connection() as conn:
        df = pd.read_sql(query, conn, params={"service": service, "since_minutes": since_minutes})
    if df.empty:
        return []
    df["window_start"] = df["window_start"].astype(str)
    df["window_end"] = df["window_end"].astype(str)
    return df.astype(object).where(df.notna(), None).to_dict("records")


@mcp.tool()
def get_service_topology() -> dict:
    """Known service call graph: who calls whom."""
    return {
        "services": ["gateway", "payment", "orders", "auth"],
        "calls": {
            "gateway": ["auth", "payment", "orders"],
            "payment": ["auth"],
            "orders": ["auth"],
            "auth": [],
        },
    }


if __name__ == "__main__":
    mcp.run()
