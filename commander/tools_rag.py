"""RAG retrieval exposed as a plain LangChain tool (in-process, not MCP —
see rag/retriever.py's docstring for why)."""
from langchain_core.tools import tool

from rag.retriever import retrieve_similar


@tool
def retrieve_similar_incidents(query: str) -> list[dict]:
    """Search runbooks and past postmortems for guidance similar to the
    given incident description. Returns up to 3 matches, each with
    `content`, `metadata` (doc_type/fault_type/service), and a similarity
    `score` (lower is more similar)."""
    return retrieve_similar(query, k=3)
