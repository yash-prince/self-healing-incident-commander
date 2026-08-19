"""actions-mcp: restart_service only. rollback_deploy/scale_replicas/drain_replica
are not implemented this phase — no rollback or replica infrastructure exists
yet (see CLAUDE.md build order / mcp-servers/README.md).

Run standalone for a smoke test: python mcp-servers/actions/server.py
"""
import subprocess
from datetime import datetime, timezone
from pathlib import Path

from mcp.server.fastmcp import FastMCP

REPO_ROOT = Path(__file__).resolve().parents[2]
SERVICES = ["gateway", "payment", "orders", "auth"]

mcp = FastMCP("actions")


@mcp.tool()
def restart_service(service: str) -> dict:
    """Restart `service` via `docker compose kill` + `up -d` — a real
    container restart (clears crashed/hung process state), not a chaos-flag
    reset. Returns success=False with diagnostic output on failure rather
    than raising, so the calling agent can see and react to it."""
    if service not in SERVICES:
        return {"service": service, "action": "restart_service", "success": False,
                "output": f"unknown service '{service}', expected one of {SERVICES}"}

    kill = subprocess.run(["docker", "compose", "kill", service],
                          cwd=REPO_ROOT, capture_output=True, text=True)
    up = subprocess.run(["docker", "compose", "up", "-d", service],
                        cwd=REPO_ROOT, capture_output=True, text=True)
    success = kill.returncode == 0 and up.returncode == 0
    return {
        "service": service,
        "action": "restart_service",
        "success": success,
        "output": (kill.stdout + kill.stderr + up.stdout + up.stderr).strip(),
        "executed_at": datetime.now(timezone.utc).isoformat(),
    }


if __name__ == "__main__":
    mcp.run()
