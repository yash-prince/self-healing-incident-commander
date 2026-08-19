"""comms-mcp: post_incident_update, create_ticket. Both write to Postgres
(incident_updates, tickets — see db/init_comms.sql), standing in for a real
chat/ticketing integration.

Run standalone for a smoke test: python mcp-servers/comms/server.py
"""
import os
import uuid
from datetime import datetime, timezone

import psycopg
from mcp.server.fastmcp import FastMCP

DATABASE_URL = os.environ.get(
    "DATABASE_URL", "postgresql://incident:incident@localhost:5432/incidents")

mcp = FastMCP("comms")


def get_connection() -> psycopg.Connection:
    return psycopg.connect(DATABASE_URL, autocommit=True)


@mcp.tool()
def post_incident_update(incident_id: str, message: str, channel: str = "ops-chat") -> dict:
    """Record a timestamped incident update (stands in for posting to Slack/Teams)."""
    posted_at = datetime.now(timezone.utc)
    with get_connection() as conn:
        conn.execute(
            "INSERT INTO incident_updates (incident_id, ts, channel, message) VALUES (%s, %s, %s, %s)",
            (incident_id, posted_at, channel, message))
    return {"incident_id": incident_id, "channel": channel, "posted_at": posted_at.isoformat()}


@mcp.tool()
def create_ticket(incident_id: str, title: str, description: str) -> dict:
    """Create a lightweight local ticket (stands in for Jira/ServiceNow),
    used when a proposed mitigation is rejected or fails."""
    ticket_id = str(uuid.uuid4())
    with get_connection() as conn:
        conn.execute(
            """INSERT INTO tickets (ticket_id, incident_id, title, description)
               VALUES (%s, %s, %s, %s)""",
            (ticket_id, incident_id, title, description))
    return {"ticket_id": ticket_id, "incident_id": incident_id, "status": "open"}


if __name__ == "__main__":
    mcp.run()
