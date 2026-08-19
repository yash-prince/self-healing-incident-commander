"""Builds the compiled LangGraph: Triage -> Investigator (loop) -> Mitigator
-> human_approval (interrupt) -> execute_action | escalate.
"""
from functools import partial

from langchain_anthropic import ChatAnthropic
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph

from commander import nodes
from commander.config import CHAT_MODEL
from commander.state import IncidentState
from commander.tools_rag import retrieve_similar_incidents


def build_graph(tools: dict):
    """`tools` is the dict of MCP tools from commander.mcp_client.get_all_tools(),
    keyed by name — augmented here with the in-process RAG tool."""
    llm = ChatAnthropic(model=CHAT_MODEL)
    all_tools = {**tools, "retrieve_similar_incidents": retrieve_similar_incidents}

    g = StateGraph(IncidentState)
    g.add_node("triage", partial(nodes.triage, llm=llm))
    g.add_node("investigator", partial(nodes.investigator, tools=all_tools, llm=llm))
    g.add_node("mitigator", partial(nodes.mitigator, llm=llm))
    g.add_node("human_approval", nodes.human_approval)
    g.add_node("execute_action", partial(nodes.execute_action, tools=all_tools))
    g.add_node("root_cause", nodes.root_cause)
    g.add_node("fix", partial(nodes.fix, tools=all_tools, llm=llm))
    g.add_node("scribe", partial(nodes.scribe, tools=all_tools))
    g.add_node("escalate", partial(nodes.escalate, tools=all_tools))

    g.add_edge(START, "triage")
    g.add_edge("triage", "investigator")
    g.add_conditional_edges("investigator", nodes.route_after_investigator,
                            {"loop": "investigator", "done": "mitigator"})
    g.add_edge("mitigator", "human_approval")
    g.add_conditional_edges("human_approval", nodes.route_after_approval,
                            {"execute": "execute_action", "escalate": "escalate"})
    # After mitigation, Root-Cause decides: code fault -> Fix loop, otherwise done.
    g.add_edge("execute_action", "root_cause")
    g.add_conditional_edges("root_cause", nodes.route_after_root_cause,
                            {"fix": "fix", "done": END})
    # Fix (Reflexion) loops until healed / exhausted retries; Scribe writes
    # the postmortem + PR; escalate opens a ticket if we ran out of retries.
    g.add_conditional_edges("fix", nodes.route_after_fix,
                            {"loop": "fix", "scribe": "scribe", "escalate": "escalate"})
    g.add_edge("scribe", END)
    g.add_edge("escalate", END)

    return g.compile(checkpointer=InMemorySaver())
