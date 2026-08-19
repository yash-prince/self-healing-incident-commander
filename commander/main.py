"""Entrypoint: python -m commander.main

Requires ANTHROPIC_API_KEY set (source .env first) and the docker-compose stack
running (traffic + collector must be live so the detector has data to poll).
"""
import asyncio
import os
import sys

from commander.detector import run_detector_loop


def check_prerequisites() -> None:
    if not os.environ.get("ANTHROPIC_API_KEY"):
        sys.exit("ANTHROPIC_API_KEY is not set. `source .env` first (see .env.example).")


if __name__ == "__main__":
    check_prerequisites()
    asyncio.run(run_detector_loop())
