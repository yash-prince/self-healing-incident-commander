"""Tails service JSONL logs into Postgres and emits 10s metric aggregates."""
import json
import os
import time
from datetime import datetime, timedelta, timezone

import psycopg

LOG_DIR = os.environ.get("LOG_DIR", "/var/log/app")
DATABASE_URL = os.environ.get(
    "DATABASE_URL", "postgresql://incident:incident@localhost:5432/incidents")
SERVICES = os.environ.get("SERVICES", "gateway,payment,orders,auth").split(",")
POLL_S = 2.0
WINDOW_S = 10
GRACE_S = 3  # wait before closing a window so slow log writes land

offsets: dict[str, int] = {}
pending_events: list[dict] = []  # request events awaiting window aggregation


def connect() -> psycopg.Connection:
    while True:
        try:
            conn = psycopg.connect(DATABASE_URL, autocommit=True)
            print("[collector] connected to postgres", flush=True)
            return conn
        except psycopg.OperationalError as exc:
            print(f"[collector] postgres not ready ({exc}); retrying", flush=True)
            time.sleep(2)


def read_new_records() -> list[dict]:
    records = []
    for svc in SERVICES:
        path = os.path.join(LOG_DIR, f"{svc}.jsonl")
        if not os.path.exists(path):
            continue
        with open(path, "rb") as f:
            f.seek(offsets.get(svc, 0))
            data = f.read()
        if not data:
            continue
        if not data.endswith(b"\n"):  # keep partial trailing line for next poll
            cut = data.rfind(b"\n")
            if cut == -1:
                continue
            data = data[:cut + 1]
        offsets[svc] = offsets.get(svc, 0) + len(data)
        for line in data.decode(errors="replace").splitlines():
            try:
                records.append(json.loads(line))
            except json.JSONDecodeError:
                continue
    return records


def insert_logs(conn: psycopg.Connection, records: list[dict]) -> None:
    if not records:
        return
    rows = []
    for r in records:
        rows.append((
            r.get("ts"), r.get("service"), r.get("level", "INFO"), r.get("event"),
            r.get("message"), r.get("method"), r.get("path"), r.get("status"),
            r.get("latency_ms"), json.dumps(r),
        ))
    with conn.cursor() as cur:
        cur.executemany(
            """INSERT INTO logs (ts, service, level, event, message, method, path,
                                 status, latency_ms, raw)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""", rows)


def floor_window(dt: datetime) -> datetime:
    return dt.replace(second=(dt.second // WINDOW_S) * WINDOW_S, microsecond=0)


def percentile(sorted_vals: list[float], p: float) -> float:
    return sorted_vals[int(p * (len(sorted_vals) - 1))]


def flush_windows(conn: psycopg.Connection, current_window: datetime) -> datetime:
    """Aggregate and insert every window that has fully passed; return next open window."""
    global pending_events
    cutoff = datetime.now(timezone.utc) - timedelta(seconds=GRACE_S)
    while current_window + timedelta(seconds=WINDOW_S) <= cutoff:
        window_end = current_window + timedelta(seconds=WINDOW_S)
        in_window, rest = [], []
        for e in pending_events:
            (in_window if current_window <= e["_ts"] < window_end else rest).append(e)
        pending_events = rest
        rows = []
        for svc in SERVICES:
            lats = sorted(e["latency_ms"] for e in in_window
                          if e["service"] == svc and e.get("latency_ms") is not None)
            count = sum(1 for e in in_window if e["service"] == svc)
            errors = sum(1 for e in in_window
                         if e["service"] == svc and (e.get("status") or 0) >= 500)
            rows.append((
                current_window, window_end, svc, count, errors,
                errors / count if count else 0.0,
                sum(lats) / len(lats) if lats else None,
                percentile(lats, 0.50) if lats else None,
                percentile(lats, 0.95) if lats else None,
            ))
        with conn.cursor() as cur:
            cur.executemany(
                """INSERT INTO metrics (window_start, window_end, service,
                                        request_count, error_count, error_rate,
                                        latency_avg_ms, latency_p50_ms, latency_p95_ms)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                   ON CONFLICT (window_start, service) DO NOTHING""", rows)
        current_window = window_end
    return current_window


def main() -> None:
    conn = connect()
    current_window = floor_window(datetime.now(timezone.utc))
    while True:
        try:
            records = read_new_records()
            insert_logs(conn, records)
            for r in records:
                if r.get("event") != "request":
                    continue
                try:
                    r["_ts"] = datetime.fromisoformat(r["ts"])
                except (KeyError, ValueError):
                    continue
                if r["_ts"] >= current_window:
                    pending_events.append(r)
            current_window = flush_windows(conn, current_window)
        except psycopg.OperationalError as exc:
            print(f"[collector] db error ({exc}); reconnecting", flush=True)
            conn = connect()
        time.sleep(POLL_S)


if __name__ == "__main__":
    main()
