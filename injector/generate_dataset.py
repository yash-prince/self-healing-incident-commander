"""Orchestrates a full training/eval dataset: a reserved clean baseline period
followed by a scheduled, non-overlapping sequence of faults covering every
(fault type, service) combination at least once.

Run via: python -m injector generate-dataset --duration-min 40 --num-faults 16 --seed 42
"""
import argparse
import random
import sys
import time
from datetime import datetime, timedelta, timezone

import psycopg

from injector.faults import DATABASE_URL, SERVICES, run_kill, run_latency

LEADING_CLEAN_S = 600  # 10 min of fault-free traffic reserved for detector training
LATENCY_CHOICES_MS = [300, 800, 1500, 3000, 6000]
LATENCY_DURATION_RANGE = (20, 45)
KILL_DURATION_RANGE = (15, 30)
GAP_RANGE_S = (45, 90)


def check_stack_is_live() -> None:
    with psycopg.connect(DATABASE_URL) as conn:
        row = conn.execute("SELECT max(ts) FROM logs").fetchone()
    last_ts = row[0] if row else None
    if last_ts is None or (datetime.now(timezone.utc) - last_ts) > timedelta(seconds=30):
        sys.exit(
            "No log activity in the last 30s — is `docker compose up -d` running? "
            "(traffic generator + collector must be live before generating a dataset)")


def build_schedule(num_faults: int, seed: int) -> list[dict]:
    rng = random.Random(seed)
    combos = [(ftype, svc) for ftype in ("latency", "container_kill") for svc in SERVICES]

    picks = []
    while len(picks) < num_faults:
        cycle = combos.copy()
        rng.shuffle(cycle)
        picks.extend(cycle)
    picks = picks[:num_faults]

    schedule = []
    for ftype, service in picks:
        if ftype == "latency":
            schedule.append({
                "type": "latency", "service": service,
                "ms": rng.choice(LATENCY_CHOICES_MS),
                "duration": rng.randint(*LATENCY_DURATION_RANGE),
                "gap": rng.uniform(*GAP_RANGE_S),
            })
        else:
            schedule.append({
                "type": "container_kill", "service": service, "ms": None,
                "duration": rng.randint(*KILL_DURATION_RANGE),
                "gap": rng.uniform(*GAP_RANGE_S),
            })
    return schedule


def print_schedule(schedule: list[dict]) -> None:
    print(f"Leading clean baseline: {LEADING_CLEAN_S}s")
    for i, f in enumerate(schedule, 1):
        mag = f"ms={f['ms']}" if f["type"] == "latency" else "kill"
        print(f"  [{i:2d}/{len(schedule)}] {f['type']:<14} service={f['service']:<8} "
              f"{mag:<9} duration={f['duration']:3d}s  gap_after={f['gap']:5.1f}s")


def validate_schedule(schedule: list[dict], duration_min: float) -> None:
    total = LEADING_CLEAN_S + sum(f["duration"] + f["gap"] for f in schedule)
    budget = duration_min * 60
    print(f"Total schedule time: {total:.0f}s ({total/60:.1f} min); budget: {budget:.0f}s "
          f"({duration_min:.1f} min)")
    if total > budget:
        sys.exit(
            f"Schedule ({total/60:.1f} min) exceeds --duration-min ({duration_min:.1f} min). "
            "Raise --duration-min, or lower --num-faults.")


def run_schedule(schedule: list[dict]) -> None:
    print(f"Waiting {LEADING_CLEAN_S}s for the leading clean baseline...")
    time.sleep(LEADING_CLEAN_S)
    print("Leading clean baseline done. Starting fault schedule.")

    for i, f in enumerate(schedule, 1):
        print(f"[{i}/{len(schedule)}] t+{i} triggering {f['type']} on {f['service']}")
        try:
            if f["type"] == "latency":
                run_latency(f["service"], f["ms"], f["duration"])
            else:
                run_kill(f["service"], f["duration"])
        except Exception as exc:
            print(f"  WARNING: fault {i} failed to execute ({exc}); "
                  "skipping it and continuing with the rest of the schedule")
            continue
        time.sleep(f["gap"])

    print("Dataset generation complete. Run `python -m injector list` to confirm "
          "every row has t_end set (no NULLs).")


def cmd_generate_dataset(args: argparse.Namespace) -> None:
    check_stack_is_live()
    schedule = build_schedule(args.num_faults, args.seed)
    print_schedule(schedule)
    validate_schedule(schedule, args.duration_min)
    if args.dry_run:
        print("--dry-run: not executing.")
        return
    run_schedule(schedule)


def add_generate_dataset_subparser(sub: argparse._SubParsersAction) -> None:
    p = sub.add_parser(
        "generate-dataset",
        help="drive a clean baseline + scheduled fault sequence for ML training/eval data")
    p.add_argument("--duration-min", type=float, default=40.0,
                    help="total time budget in minutes (default 40)")
    p.add_argument("--num-faults", type=int, default=16,
                    help="number of faults to schedule (default 16, covers all "
                         "type/service combos at least twice)")
    p.add_argument("--seed", type=int, default=42, help="seed for the fault schedule")
    p.add_argument("--dry-run", action="store_true",
                    help="print the planned schedule and exit without running it")
    p.set_defaults(func=cmd_generate_dataset)
