"""Fault injector v0 CLI. Every injection is recorded in ground_truth.

Usage (from repo root, host side):
    python -m injector latency --service payment --ms 5000 --duration 120
    python -m injector kill --service orders --duration 60
    python -m injector list
    python -m injector generate-dataset --duration-min 40 --num-faults 16 --seed 42
"""
import argparse

import psycopg

from injector.faults import CHAOS_PORTS, CODE_PATCHES, DATABASE_URL, run_code_fault, run_kill, run_latency
from injector.generate_dataset import add_generate_dataset_subparser


def cmd_kill(args: argparse.Namespace) -> None:
    run_kill(args.service, args.duration)


def cmd_latency(args: argparse.Namespace) -> None:
    run_latency(args.service, args.ms, args.duration)


def cmd_code_fault(args: argparse.Namespace) -> None:
    run_code_fault(args.type, args.duration)


def cmd_list(_: argparse.Namespace) -> None:
    with psycopg.connect(DATABASE_URL) as conn:
        rows = conn.execute(
            """SELECT fault_id, type, service, t_start, t_end
               FROM ground_truth ORDER BY t_start""").fetchall()
    for fault_id, ftype, service, t_start, t_end in rows:
        end = t_end.strftime("%H:%M:%S") if t_end else "ACTIVE"
        print(f"{fault_id}  {ftype:<15} {service:<8} "
              f"{t_start.strftime('%Y-%m-%d %H:%M:%S')} -> {end}")


def main() -> None:
    parser = argparse.ArgumentParser(prog="injector")
    sub = parser.add_subparsers(dest="command", required=True)

    p_kill = sub.add_parser("kill", help="kill a container, restore after duration")
    p_kill.add_argument("--service", required=True, choices=CHAOS_PORTS)
    p_kill.add_argument("--duration", type=int, default=60, help="seconds until restore")
    p_kill.set_defaults(func=cmd_kill)

    p_lat = sub.add_parser("latency", help="inject fixed latency via /_chaos flag")
    p_lat.add_argument("--service", required=True, choices=CHAOS_PORTS)
    p_lat.add_argument("--ms", type=int, default=5000)
    p_lat.add_argument("--duration", type=int, default=120, help="seconds until cleared")
    p_lat.set_defaults(func=cmd_latency)

    p_code = sub.add_parser("code-fault", help="apply a code patch, rebuild, revert after duration")
    p_code.add_argument("--type", required=True, choices=list(CODE_PATCHES),
                        help="fault type: " + ", ".join(CODE_PATCHES))
    p_code.add_argument("--duration", type=int, default=120, help="seconds before revert")
    p_code.set_defaults(func=cmd_code_fault)

    p_list = sub.add_parser("list", help="show ground_truth entries")
    p_list.set_defaults(func=cmd_list)

    add_generate_dataset_subparser(sub)

    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
