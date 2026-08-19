"""Shared fault primitives: recording ground_truth + executing kill/latency/code faults.

Split out of __main__.py so generate_dataset.py can reuse them without a
circular import (both __main__.py and generate_dataset.py import this module;
this module imports neither of them).
"""
import os
import subprocess
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

import httpx
import psycopg

REPO_ROOT = Path(__file__).resolve().parents[1]
DATABASE_URL = os.environ.get(
    "DATABASE_URL", "postgresql://incident:incident@localhost:5432/incidents")
CHAOS_PORTS = {"gateway": 8000, "payment": 8001, "orders": 8002, "auth": 8003}
SERVICES = list(CHAOS_PORTS)

# Each code fault: file path (relative to REPO_ROOT), before/after strings, signature.
CODE_PATCHES: dict[str, dict] = {
    "bad_timeout": {
        "service": "payment",
        "file": "services/payment/app.py",
        "signature": "httpx.TimeoutException calling auth; 504 spike on payment",
        "before": "async with httpx.AsyncClient(timeout=2.0) as client:",
        "after":  "async with httpx.AsyncClient(timeout=0.001) as client:",
    },
    "flipped_comparison": {
        "service": "payment",
        "file": "services/payment/app.py",
        "signature": "valid charge amounts rejected with 400; flipped <= to >=",
        "before": "    if req.amount <= 0:",
        "after":  "    if req.amount >= 0:",
    },
    "wrong_dict_key": {
        "service": "payment",
        "file": "services/payment/app.py",
        "signature": "KeyError: 'ttl' in PROCESSOR_CONFIG; unhandled KeyError 500s",
        "before": 'proc_timeout = PROCESSOR_CONFIG["timeout"]',
        "after":  'proc_timeout = PROCESSOR_CONFIG["ttl"]',
    },
    "removed_null_check": {
        "service": "payment",
        "file": "services/payment/app.py",
        "signature": "AttributeError: 'NoneType' has no attribute 'lower'; 500s on every charge",
        "before": "    cache_key = req.idempotency_key.lower() if req.idempotency_key is not None else None",
        "after":  "    cache_key = req.idempotency_key.lower()",
    },
    "orders_empty_check_flipped": {
        "service": "orders",
        "file": "services/orders/app.py",
        "signature": "orders POST /orders returns 400 on valid non-empty items; empty-check condition flipped",
        "before": "    if not req.items:",
        "after":  "    if req.items:",
    },
    "gateway_status_check_flipped": {
        "service": "gateway",
        "file": "services/gateway/app.py",
        "signature": "gateway /api/checkout forwards payment success as final response; downstream status_code != 200 check flipped",
        "before": "    if pay.status_code != 200:",
        "after":  "    if pay.status_code == 200:",
    },
    "auth_verify_flipped": {
        "service": "auth",
        "file": "services/auth/app.py",
        "signature": "auth /verify returns 401 on valid tok_ tokens; startswith condition flipped",
        "before": '    if not req.token.startswith("tok_"):',
        "after":  '    if req.token.startswith("tok_"):',
    },
}


def record_start(fault_type: str, service: str, signature: str, file: str | None = None) -> str:
    fault_id = str(uuid.uuid4())
    with psycopg.connect(DATABASE_URL, autocommit=True) as conn:
        conn.execute(
            """INSERT INTO ground_truth (fault_id, type, service, file,
                                         expected_signature, t_start)
               VALUES (%s, %s, %s, %s, %s, %s)""",
            (fault_id, fault_type, service, file, signature,
             datetime.now(timezone.utc)))
    return fault_id


def record_end(fault_id: str) -> None:
    with psycopg.connect(DATABASE_URL, autocommit=True) as conn:
        conn.execute("UPDATE ground_truth SET t_end = %s WHERE fault_id = %s",
                     (datetime.now(timezone.utc), fault_id))


def run_kill(service: str, duration: int) -> str:
    """Kill service's container, wait `duration`s, always restore + close out
    the ground_truth row even if the wait is interrupted or restore fails
    partway (this function is used unattended by generate_dataset.py)."""
    subprocess.run(["docker", "compose", "kill", service], cwd=REPO_ROOT, check=True)
    fault_id = record_start(
        "container_kill", service,
        "request_count drops to 0; callers log downstream_error "
        f"'{service} unreachable'; 502 error_rate spike at callers")
    print(f"[{fault_id}] killed {service}; restoring in {duration}s")
    try:
        time.sleep(duration)
    finally:
        subprocess.run(["docker", "compose", "up", "-d", service], cwd=REPO_ROOT, check=True)
        record_end(fault_id)
        print(f"[{fault_id}] {service} restored")
    return fault_id


def _docker_compose(args: list[str]) -> None:
    subprocess.run(["docker", "compose"] + args, cwd=REPO_ROOT, check=True)


def run_code_fault(fault_type: str, duration: int) -> str:
    """Apply a pre-written code patch, commit, rebuild+redeploy, restore after duration."""
    patch = CODE_PATCHES[fault_type]
    service = patch["service"]
    rel_path = patch["file"]
    target = REPO_ROOT / rel_path

    original = target.read_text()
    if patch["before"] not in original:
        raise RuntimeError(
            f"patch target not found in {rel_path} — is the service code in the expected state?")

    patched = original.replace(patch["before"], patch["after"], 1)
    target.write_text(patched)
    subprocess.run(["git", "add", rel_path], cwd=REPO_ROOT, check=True)
    subprocess.run(["git", "commit", "-m", f"fault: {fault_type} on {service}"],
                   cwd=REPO_ROOT, check=True)
    _docker_compose(["up", "-d", "--build", service])

    fault_id = record_start(fault_type, service, patch["signature"], rel_path)
    print(f"[{fault_id}] code fault '{fault_type}' applied to {rel_path}; "
          f"reverting in {duration}s")
    try:
        time.sleep(duration)
    finally:
        target.write_text(original)
        subprocess.run(["git", "add", rel_path], cwd=REPO_ROOT, check=True)
        # --allow-empty: Fix agent may have already committed an identical
        # restore during the fault window, leaving nothing to stage here.
        # An empty revert commit preserves the "every fault has a paired
        # revert entry in git log" invariant that eval scripts rely on.
        subprocess.run(["git", "commit", "--allow-empty",
                        "-m", f"revert: {fault_type} on {service}"],
                       cwd=REPO_ROOT, check=True)
        _docker_compose(["up", "-d", "--build", service])
        record_end(fault_id)
        print(f"[{fault_id}] '{fault_type}' reverted on {service}")
    return fault_id


def run_latency(service: str, ms: int, duration: int) -> str:
    """Set service's /_chaos latency, wait `duration`s, always clear it +
    close out the ground_truth row (see run_kill docstring)."""
    url = f"http://localhost:{CHAOS_PORTS[service]}/_chaos"
    httpx.post(url, json={"latency_ms": ms}, timeout=5)
    fault_id = record_start(
        "latency", service,
        f"latency_ms={ms} on every request; p95 latency spike; "
        "504 downstream_error timeouts at callers if above their timeout")
    print(f"[{fault_id}] latency {ms}ms on {service}; clearing in {duration}s")
    try:
        time.sleep(duration)
    finally:
        httpx.post(url, json={"latency_ms": 0}, timeout=5)
        record_end(fault_id)
        print(f"[{fault_id}] latency cleared on {service}")
    return fault_id
