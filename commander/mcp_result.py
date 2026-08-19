"""Parses MCP tool call results back into plain Python values.

Empirically (verified against mcp==1.28.1 / langchain-mcp-adapters==0.3.1),
.ainvoke() on an MCP-derived tool returns a list of {"type": "text", "text":
...} content blocks — ONE BLOCK PER TOP-LEVEL JSON VALUE the server function
returned, not one block containing a JSON array. So a server function
returning a single dict produces a 1-element block list; a function
returning list[dict] produces one block per list item. Both shapes are a
1-element outer list when the underlying list happens to have exactly one
row — genuinely ambiguous from the wire format alone. We resolve it using
our own knowledge of each tool's declared return type (dict vs list),
since we wrote all these tools ourselves.
"""
import json


def _parse_blocks(result) -> list:
    if not isinstance(result, list):
        return result
    parsed = []
    for block in result:
        if isinstance(block, dict) and "text" in block:
            try:
                parsed.append(json.loads(block["text"]))
            except (json.JSONDecodeError, TypeError):
                parsed.append(block["text"])
        else:
            parsed.append(block)
    return parsed


def parse_dict_result(result) -> dict:
    """For MCP tools whose underlying function returns a single dict
    (get_service_topology, restart_service, post_incident_update, create_ticket)."""
    blocks = _parse_blocks(result)
    return blocks[0] if blocks else {}


def parse_list_result(result) -> list:
    """For MCP tools whose underlying function returns list[dict]
    (query_logs, get_metrics)."""
    return _parse_blocks(result)
