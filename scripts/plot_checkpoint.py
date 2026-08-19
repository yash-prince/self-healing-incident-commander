"""Checkpoint 1 plot: error_rate + p95 latency per service, fault windows shaded."""
import os
from datetime import datetime, timezone

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import psycopg

DATABASE_URL = os.environ.get(
    "DATABASE_URL", "postgresql://incident:incident@localhost:5432/incidents")
OUT = os.path.join(os.path.dirname(__file__), "..", "artifacts", "checkpoint.png")


def main() -> None:
    with psycopg.connect(DATABASE_URL) as conn:
        metrics = conn.execute(
            """SELECT window_start, service, error_rate, latency_p95_ms, request_count
               FROM metrics ORDER BY window_start""").fetchall()
        faults = conn.execute(
            """SELECT type, service, t_start, t_end FROM ground_truth
               ORDER BY t_start""").fetchall()

    if not metrics:
        raise SystemExit("no metrics yet — is the stack running?")

    services = sorted({m[1] for m in metrics})
    fig, (ax_err, ax_lat) = plt.subplots(2, 1, figsize=(14, 8), sharex=True)

    for svc in services:
        pts = [(m[0], m[2], m[3]) for m in metrics if m[1] == svc]
        ts = [p[0] for p in pts]
        ax_err.plot(ts, [p[1] for p in pts], label=svc, linewidth=1.2)
        ax_lat.plot(ts, [p[2] for p in pts], label=svc, linewidth=1.2)

    for ftype, fsvc, t_start, t_end in faults:
        t_end = t_end or datetime.now(timezone.utc)
        for ax in (ax_err, ax_lat):
            ax.axvspan(t_start, t_end, alpha=0.15, color="red")
        ax_err.text(t_start, ax_err.get_ylim()[1] * 0.95, f"{ftype}\n({fsvc})",
                    fontsize=8, va="top")

    ax_err.set_ylabel("error_rate (5xx / requests, 10s windows)")
    ax_err.legend(loc="upper right", fontsize=8)
    ax_lat.set_ylabel("latency p95 (ms)")
    ax_lat.set_xlabel("time (UTC)")
    fig.suptitle("Layer 0 checkpoint: injected faults visible in error_rate / latency")
    fig.tight_layout()

    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    fig.savefig(OUT, dpi=120)
    print(f"wrote {os.path.abspath(OUT)}  ({len(metrics)} metric rows, {len(faults)} faults)")


if __name__ == "__main__":
    main()
