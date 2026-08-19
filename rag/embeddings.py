"""LangChain Embeddings wrapper around chromadb's DefaultEmbeddingFunction (ONNX, no torch)."""
from typing import List

from chromadb.utils.embedding_functions import DefaultEmbeddingFunction
from langchain_core.embeddings import Embeddings

_ef: DefaultEmbeddingFunction | None = None


class ChromaDefaultEmbeddings(Embeddings):
    def __init__(self):
        global _ef
        if _ef is None:
            _ef = DefaultEmbeddingFunction()
        self._ef = _ef

    def embed_documents(self, texts: List[str]) -> List[List[float]]:
        return self._ef(texts)

    def embed_query(self, text: str) -> List[float]:
        return self._ef([text])[0]
