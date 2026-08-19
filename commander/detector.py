"""Live-inference polling loop: scores incoming metrics windows against the
trained per-service IsolationForest models and fires an incident when one
flags an anomaly outside its cooldown.
"""
import asyncio
import os
import time
from datetime import datetime, timezone

import joblib
import pandas as pd
import psycopg

from commander.cli import run_incident
from commander.config import COOLDOWN_S, DATABASE_URL, POLL_S, SERVICES
from commander.graph import build_graph
from commander.mcp_client import build_mcp_client, get_all_tools
from commander.state import build_initial_state
from ml.common.features_anomaly import metrics_to_feature_matrix

MODELS_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                          "ml", "models", "anomaly")


def load_models() -> dict:
    return {svc: joblib.load(os.path.join(MODELS_DIR, f"{svc}.joblib")) for svc in SERVICES}


def connect() -> psycopg.Connection:
    while True:
        try:
            conn = psycopg.connect(DATABASE_URL)
            print("detector: connected to postgres")
            return conn
        except psycopg.OperationalError as exc:
            print(f"detector: postgres not ready ({exc}); retrying")
            time.sleep(2)


def fetch_new_metrics(conn, service: str, since: datetime) -> pd.DataFrame:
    return pd.read_sql(
        """SELECT window_start, window_end, request_count, error_count, error_rate,
                  latency_avg_ms, latency_p50_ms, latency_p95_ms
           FROM metrics WHERE service = %(service)s AND window_start > %(since)s
           ORDER BY window_start""",
        conn, params={"service": service, "since": since})


async def run_detector_loop() -> None:
    models = load_models()
    mcp_client = build_mcp_client()
    tools = await get_all_tools(mcp_client)
    graph = build_graph(tools)

    now = datetime.now(timezone.utc)
    last_seen = {svc: now for svc in SERVICES}
    last_fired = {svc: None for svc in SERVICES}
    handling_incident = False

    print(f"detector: polling every {POLL_S}s, cooldown {COOLDOWN_S}s, "
          f"watching {SERVICES} from {now.isoformat()}")

    conn = connect()
    while True:
        try:
            for service in SERVICES:
                df = fetch_new_metrics(conn, service, last_seen[service])
                if df.empty:
                    continue
                last_seen[service] = df["window_start"].max()

                model = models[service]
                X = metrics_to_feature_matrix(df)
                fired_mask = model.predict(X) == -1
                if not fired_mask.any():
                    continue

                fired_at = datetime.now(timezone.utc)
                in_cooldown = (last_fired[service] is not None and
                              (fired_at - last_fired[service]).total_seconds() < COOLDOWN_S)
                if in_cooldown:
                    continue

                if handling_incident:
                    print(f"detector: skipping concurrent incident on {service} — "
                          "single incident at a time by design")
                    continue

                last_fired[service] = fired_at
                row_idx = fired_mask.argmax()  # first anomalous row this poll
                row = df.iloc[row_idx]
                score = float(-model.decision_function(X[[row_idx]])[0])
                # Explicitly cast every value to a native Python type — pandas
                # hands back numpy scalars (e.g. numpy.int64), which the
                # LangGraph checkpointer's msgpack serializer rejects.
                window = {
                    "window_start": str(row["window_start"]),
                    "window_end": str(row["window_end"]),
                    "request_count": int(row["request_count"]),
                    "error_count": int(row["error_count"]),
                    "error_rate": float(row["error_rate"]),
                    "latency_avg_ms": float(row["latency_avg_ms"]) if pd.notna(row["latency_avg_ms"]) else None,
                    "latency_p50_ms": float(row["latency_p50_ms"]) if pd.notna(row["latency_p50_ms"]) else None,
                    "latency_p95_ms": float(row["latency_p95_ms"]) if pd.notna(row["latency_p95_ms"]) else None,
                }

                initial_state = build_initial_state(service, score, window)
                handling_incident = True
                try:
                    await run_incident(graph, initial_state)
                finally:
                    handling_incident = False
        except psycopg.OperationalError as exc:
            print(f"detector: db error ({exc}); reconnecting")
            conn = connect()

        await asyncio.sleep(POLL_S)


if __name__ == "__main__":
    asyncio.run(run_detector_loop())
