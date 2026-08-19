"""Wires the 4 MCP servers as stdio subprocesses and exposes their tools as
LangChain tools for the commander's LLM nodes to call."""
import os
import sys

from langchain_mcp_adapters.client import MultiServerMCPClient

from commander.config import REPO_ROOT

_PYTHON = sys.executable


def build_mcp_client() -> MultiServerMCPClient:
    def server(name: str) -> dict:
        return {
            "command": _PYTHON,
            "args": [os.path.join(REPO_ROOT, "mcp-servers", name, "server.py")],
            "transport": "stdio",
        }

    return MultiServerMCPClient({
        "observability": server("observability"),
        "actions": server("actions"),
        "comms": server("comms"),
        "repo": server("repo"),
    })


async def get_all_tools(client: MultiServerMCPClient) -> dict:
    """Returns tools keyed by name for easy lookup by nodes.py."""
    tools = await client.get_tools()
    return {t.name: t for t in tools}
