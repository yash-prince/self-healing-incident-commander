"""repo-mcp: read_file, list_files, apply_patch, run_tests, create_pr.

Scoped to services/<name>/ via a fixed service allowlist and a resolve()+
relative_to() boundary check — a `path` argument containing `..` that escapes
the service directory is rejected as an error dict, never followed.

Run standalone for a smoke test: python mcp-servers/repo/server.py
"""
import json
import os
import subprocess
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path

import psycopg
from mcp.server.fastmcp import FastMCP

REPO_ROOT = Path(__file__).resolve().parents[2]
SERVICES_DIR = REPO_ROOT / "services"
SERVICES = ["gateway", "payment", "orders", "auth"]
TEST_TIMEOUT_S = 60
_TAIL_CHARS = 4000

DATABASE_URL = os.environ.get(
    "DATABASE_URL", "postgresql://incident:incident@localhost:5432/incidents")

mcp = FastMCP("repo")


def get_connection() -> psycopg.Connection:
    return psycopg.connect(DATABASE_URL, autocommit=True)


def _resolve_scoped(service: str, path: str) -> Path:
    """Return the absolute Path for `path` under services/<service>/, or raise
    ValueError if `service` is unknown or `path` escapes the service dir."""
    if service not in SERVICES:
        raise ValueError(f"unknown service '{service}', expected one of {SERVICES}")
    base = (SERVICES_DIR / service).resolve()
    target = (base / path).resolve()
    target.relative_to(base)  # raises ValueError on escape
    return target


def _tail(s: str, n: int = _TAIL_CHARS) -> str:
    return s if len(s) <= n else "…" + s[-n:]


@mcp.tool()
def read_file(service: str, path: str) -> dict:
    """Read a file under services/<service>/. Returns {"content": str,
    "exists": bool} on success. On unknown service, path escape, or missing
    file, returns {"success": False, "error": ...} — never raises."""
    try:
        target = _resolve_scoped(service, path)
    except ValueError as exc:
        return {"service": service, "path": path, "success": False, "error": str(exc)}

    if not target.is_file():
        return {"service": service, "path": path, "success": False,
                "exists": False, "error": f"file not found: {path}"}
    return {"service": service, "path": path, "success": True, "exists": True,
            "content": target.read_text()}


@mcp.tool()
def list_files(service: str, subdir: str = ".") -> dict:
    """List all .py files under services/<service>/<subdir>/ (recursive),
    excluding __pycache__/. Returns paths relative to the service directory."""
    try:
        base = _resolve_scoped(service, subdir)
    except ValueError as exc:
        return {"service": service, "subdir": subdir, "success": False, "error": str(exc)}

    if not base.is_dir():
        return {"service": service, "subdir": subdir, "success": False,
                "error": f"not a directory: {subdir}"}

    service_root = (SERVICES_DIR / service).resolve()
    files = []
    for p in sorted(base.rglob("*.py")):
        if "__pycache__" in p.parts:
            continue
        files.append(str(p.relative_to(service_root)))
    return {"service": service, "subdir": subdir, "success": True, "files": files}


@mcp.tool()
def apply_patch(service: str, path: str, before: str, after: str) -> dict:
    """Replace exactly one occurrence of `before` with `after` in
    services/<service>/<path>. Refuses if `before` is missing or appears more
    than once — the caller must disambiguate with more context. Writes the
    file but does NOT commit or rebuild; use create_pr for that."""
    try:
        target = _resolve_scoped(service, path)
    except ValueError as exc:
        return {"service": service, "path": path, "success": False, "error": str(exc)}

    if not target.is_file():
        return {"service": service, "path": path, "success": False,
                "error": f"file not found: {path}"}

    original = target.read_text()
    count = original.count(before)
    if count == 0:
        return {"service": service, "path": path, "success": False,
                "error": "`before` string not found in file"}
    if count > 1:
        return {"service": service, "path": path, "success": False,
                "error": f"`before` string matches {count} times; expand it for a unique match"}

    target.write_text(original.replace(before, after, 1))
    return {"service": service, "path": path, "success": True,
            "output": f"replaced 1 occurrence in {path}"}


@mcp.tool()
def revert_file(service: str, path: str) -> dict:
    """Reset services/<service>/<path> to its state at HEAD via `git checkout`.
    Used by the Fix agent between Reflexion iterations so each attempt starts
    from a clean base rather than stacking on the previous failed patch."""
    try:
        target = _resolve_scoped(service, path)
    except ValueError as exc:
        return {"service": service, "path": path, "success": False, "error": str(exc)}

    rel = str(target.relative_to(REPO_ROOT))
    r = subprocess.run(["git", "checkout", "HEAD", "--", rel],
                       cwd=REPO_ROOT, capture_output=True, text=True)
    if r.returncode != 0:
        return {"service": service, "path": path, "success": False,
                "output": (r.stdout + r.stderr).strip()}
    return {"service": service, "path": path, "success": True,
            "output": f"reverted {rel} to HEAD"}


@mcp.tool()
def run_tests(service: str, test_filter: str | None = None) -> dict:
    """Run `pytest` inside services/<service>/ (per-service isolation — see
    CLAUDE.md §7). Uses the same Python interpreter as this server (the repo
    .venv) so fastapi/httpx are available. Optional pytest -k `test_filter`.
    Stdout/stderr are tailed to the last few KB."""
    if service not in SERVICES:
        return {"service": service, "success": False,
                "error": f"unknown service '{service}', expected one of {SERVICES}"}

    args = [sys.executable, "-m", "pytest", "-x", "--tb=short"]
    if test_filter:
        args += ["-k", test_filter]

    started = datetime.now(timezone.utc)
    try:
        proc = subprocess.run(args, cwd=SERVICES_DIR / service,
                              capture_output=True, text=True, timeout=TEST_TIMEOUT_S)
    except subprocess.TimeoutExpired as exc:
        return {"service": service, "success": False, "exit_code": None,
                "stdout_tail": _tail(exc.stdout or ""),
                "stderr_tail": _tail(exc.stderr or ""),
                "duration_s": TEST_TIMEOUT_S,
                "error": f"pytest exceeded {TEST_TIMEOUT_S}s"}
    duration_s = (datetime.now(timezone.utc) - started).total_seconds()
    return {"service": service, "success": proc.returncode == 0,
            "exit_code": proc.returncode,
            "stdout_tail": _tail(proc.stdout),
            "stderr_tail": _tail(proc.stderr),
            "duration_s": round(duration_s, 2)}


@mcp.tool()
def create_pr(service: str, incident_id: str, title: str, description: str,
              files_changed: list[str]) -> dict:
    """Commit the current working-tree changes for `service`, rebuild+redeploy
    its container so the fix goes live, and record a stub PR row in
    pull_requests. Returns pr_id, pr_url (synthetic), commit_sha, success.
    On no-op (nothing staged) or subprocess failure, returns success=False
    with the failure output rather than raising."""
    if service not in SERVICES:
        return {"service": service, "success": False,
                "error": f"unknown service '{service}', expected one of {SERVICES}"}

    validated: list[str] = []
    for rel in files_changed:
        try:
            target = _resolve_scoped(service, rel)
        except ValueError as exc:
            return {"service": service, "success": False,
                    "error": f"invalid files_changed entry '{rel}': {exc}"}
        validated.append(str(target.relative_to(REPO_ROOT)))

    add = subprocess.run(["git", "add", *validated], cwd=REPO_ROOT,
                         capture_output=True, text=True)
    if add.returncode != 0:
        return {"service": service, "success": False, "stage": "git add",
                "output": (add.stdout + add.stderr).strip()}

    commit_msg = f"fix: {title} (incident {incident_id})"
    commit = subprocess.run(["git", "commit", "-m", commit_msg], cwd=REPO_ROOT,
                            capture_output=True, text=True)
    if commit.returncode != 0:
        return {"service": service, "success": False, "stage": "git commit",
                "output": (commit.stdout + commit.stderr).strip()}

    sha = subprocess.run(["git", "rev-parse", "HEAD"], cwd=REPO_ROOT,
                         capture_output=True, text=True)
    commit_sha = sha.stdout.strip() if sha.returncode == 0 else None

    build = subprocess.run(["docker", "compose", "up", "-d", "--build", service],
                           cwd=REPO_ROOT, capture_output=True, text=True)
    if build.returncode != 0:
        return {"service": service, "success": False, "stage": "docker rebuild",
                "commit_sha": commit_sha,
                "output": (build.stdout + build.stderr).strip()}

    pr_id = str(uuid.uuid4())
    with get_connection() as conn:
        conn.execute(
            """INSERT INTO pull_requests (pr_id, incident_id, service, title,
                                          description, files_changed, commit_sha)
               VALUES (%s, %s, %s, %s, %s, %s::jsonb, %s)""",
            (pr_id, incident_id, service, title, description,
             json.dumps(validated), commit_sha))

    return {
        "pr_id": pr_id,
        "pr_url": f"stub://pr/{pr_id}",
        "commit_sha": commit_sha,
        "service": service,
        "incident_id": incident_id,
        "success": True,
        "created_at": datetime.now(timezone.utc).isoformat(),
    }


if __name__ == "__main__":
    mcp.run()
