"""MTTR (mean time to recovery) report: agent-driven vs manual baseline.

Reads Postgres tables written during real incidents:
  - `ground_truth`      (fault injection start/end)
  - `incident_updates`  (mitigation post-events)
  - `pull_requests`     (Scribe's create_pr rows)

For each fault_id in ground_truth, computes:
  - detect_to_mitigate — how long from fault start until a mitigation update
                          posts to incident_updates
  - detect_to_heal     — how long from fault start until create_pr's row lands
                          in pull_requests (only for code faults that fix)

Aggregates and prints against a manual-baseline figure from Google's SRE
research / DORA "State of DevOps" reports, which put median incident MTTR in
the 30–120 min range for on-call responders (source cited below).

Run: .venv/bin/python -m scripts.mttr_report
"""
from __future__ import annotations

import os
import statistics
from datetime import datetime

import psycopg

DATABASE_URL = os.environ.get(
    "DATABASE_URL", "postgresql://incident:incident@localhost:5432/incidents")

# DORA / Google SRE reference: median MTTR for high-performing teams is under
# one hour but a large tail extends to hours (see "Accelerate: State of DevOps
# 2019", and Beyer et al., *Site Reliability Engineering*). For a mid-tier
# team responding to a novel code fault (locate → patch → deploy), 30 min is
# a defensible optimistic figure. We use this as the comparison baseline.
MANUAL_BASELINE_MINUTES = 30.0
MANUAL_BASELINE_SOURCE = (
    "DORA State of DevOps 2019; Beyer et al., Site Reliability Engineering (2016).")


def _seconds(a: datetime, b: datetime) -> float | None:
    if a is None or b is None:
        return None
    return (b - a).total_seconds()


def load_incidents() -> list[dict]:
    """Join ground_truth with the first mitigation update + first PR row."""
    with psycopg.connect(DATABASE_URL) as conn:
        rows = conn.execute("""
            SELECT gt.fault_id, gt.type, gt.service, gt.file, gt.t_start, gt.t_end,
                   (SELECT min(iu.ts) FROM incident_updates iu
                     WHERE iu.ts BETWEEN gt.t_start AND coalesce(gt.t_end, now())
                       AND iu.message LIKE 'Executed%%') AS t_mitigate,
                   (SELECT min(pr.created_at) FROM pull_requests pr
                     WHERE pr.created_at BETWEEN gt.t_start AND coalesce(gt.t_end, now())
                       AND pr.service = gt.service) AS t_pr
              FROM ground_truth gt
             ORDER BY gt.t_start DESC
        """).fetchall()
    return [
        {"fault_id": r[0], "type": r[1], "service": r[2], "file": r[3],
         "t_start": r[4], "t_end": r[5],
         "detect_to_mitigate_s": _seconds(r[4], r[6]),
         "detect_to_heal_s": _seconds(r[4], r[7])}
        for r in rows
    ]


def summarize(values: list[float], label: str) -> None:
    values = [v for v in values if v is not None]
    if not values:
        print(f"  {label:24s}  (no samples)")
        return
    m = statistics.mean(values)
    med = statistics.median(values)
    print(f"  {label:24s}  n={len(values):<3}  mean={m/60:5.2f}m  median={med/60:5.2f}m  "
          f"min={min(values)/60:5.2f}m  max={max(values)/60:5.2f}m")


def main() -> None:
    incidents = load_incidents()
    if not incidents:
        print("No incidents found in ground_truth. Run at least one fault +")
        print("commander cycle first (see README quickstart).")
        return

    print(f"Loaded {len(incidents)} incidents from ground_truth.\n")

    print("Per-incident timings (minutes):")
    print(f"  {'fault_type':28s} {'service':10s} {'to_mitigate':>12s} {'to_heal':>10s}")
    for inc in incidents[:20]:
        mit = inc["detect_to_mitigate_s"]
        heal = inc["detect_to_heal_s"]
        print(f"  {inc['type']:28s} {inc['service']:10s} "
              f"{(f'{mit/60:8.2f}m' if mit else '     n/a'):>12s} "
              f"{(f'{heal/60:6.2f}m' if heal else '   n/a'):>10s}")
    if len(incidents) > 20:
        print(f"  … ({len(incidents) - 20} more)")

    print("\nAggregate (agent-driven MTTR):")
    summarize([i["detect_to_mitigate_s"] for i in incidents], "detect → mitigate")
    summarize([i["detect_to_heal_s"] for i in incidents], "detect → heal (PR opened)")

    print(f"\nManual baseline: ~{MANUAL_BASELINE_MINUTES:.0f} minutes median MTTR")
    print(f"  Source: {MANUAL_BASELINE_SOURCE}")

    heal_values = [i["detect_to_heal_s"] / 60 for i in incidents
                   if i["detect_to_heal_s"] is not None]
    if heal_values:
        agent_median = statistics.median(heal_values)
        speedup = MANUAL_BASELINE_MINUTES / agent_median if agent_median else float("inf")
        print(f"  Agent median: {agent_median:.2f}m → ~{speedup:.1f}× faster than manual baseline")
    else:
        print("  (no completed heal cycles yet — inject a code fault + run commander end-to-end)")


if __name__ == "__main__":
    main()
