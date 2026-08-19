"""Retrieval interface used by the Investigator (in-process, not via MCP —
CLAUDE.md scopes the MCP-only rule to service code/Postgres access, not the
RAG vector store)."""
import os

from langchain_chroma import Chroma
from rag.config import COLLECTION_NAME, PERSIST_DIR
from rag.embeddings import ChromaDefaultEmbeddings

_store = None


def get_store() -> Chroma:
    global _store
    if _store is None:
        _store = Chroma(collection_name=COLLECTION_NAME,
                        embedding_function=ChromaDefaultEmbeddings(),
                        persist_directory=PERSIST_DIR)
    return _store


def retrieve_similar(query: str, k: int = 3) -> list[dict]:
    results = get_store().similarity_search_with_score(query, k=k)
    return [{"content": doc.page_content, "metadata": doc.metadata, "score": float(score)}
            for doc, score in results]
