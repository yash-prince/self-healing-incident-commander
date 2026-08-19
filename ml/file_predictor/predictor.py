"""File-relevance predictor ③ — TF-IDF/BM25 baseline.

Grounding: IR-based fault localization; BugLocator (Zhou et al., ICSE 2012)
canonical baseline; TF-IDF retrieval over source code.

Usage:
    from ml.file_predictor.predictor import FileRelevancePredictor
    p = FileRelevancePredictor()
    p.index()
    top5 = p.predict("TimeoutException calling auth", k=5)
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import List

import numpy as np
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity

REPO_ROOT = Path(__file__).resolve().parents[2]
SERVICES_DIR = REPO_ROOT / "services"

# When TF-IDF top-1 similarity falls below this, the query shares almost no
# vocabulary with any indexed file (typical for paraphrased or out-of-domain
# error signatures). Fall back to sentence-embedding retrieval, which is
# vocabulary-agnostic. Empirically the seen 7-fault signatures score 0.08+,
# so this threshold triggers only on genuinely off-domain queries.
EMBEDDING_FALLBACK_THRESHOLD = 0.05


def _tokenize(text: str) -> str:
    """Split camelCase/snake_case identifiers into tokens for better recall."""
    text = re.sub(r"([a-z])([A-Z])", r"\1 \2", text)
    text = re.sub(r"[^a-zA-Z0-9]+", " ", text)
    return text.lower()


class FileRelevancePredictor:
    def __init__(self) -> None:
        self._vectorizer: TfidfVectorizer | None = None
        self._matrix = None
        self._file_paths: List[str] = []
        # Embedding-based fallback index, populated lazily on first fallback
        # trigger so index() stays cheap when no fallback is ever needed.
        self._embedding_fn = None
        self._file_embeddings: np.ndarray | None = None
        self._raw_docs: List[str] = []

    def index(self, services_dir: Path = SERVICES_DIR) -> None:
        """Index all .py files under services_dir."""
        docs, paths, raw = [], [], []
        for path in sorted(services_dir.rglob("*.py")):
            if "__pycache__" in path.parts or "test" in path.name:
                continue
            try:
                content = path.read_text(errors="ignore")
            except OSError:
                continue
            docs.append(_tokenize(content))
            raw.append(content)
            paths.append(path.relative_to(REPO_ROOT).as_posix())

        self._vectorizer = TfidfVectorizer(ngram_range=(1, 2), sublinear_tf=True)
        self._matrix = self._vectorizer.fit_transform(docs)
        self._file_paths = paths
        self._raw_docs = raw
        # Reset embedding cache so re-index() forces a rebuild if it triggers.
        self._file_embeddings = None

    def predict(self, query: str, k: int = 5) -> List[str]:
        """Return top-k file paths most relevant to the error signature query."""
        return [path for path, _ in self.predict_with_scores(query, k)]

    def predict_with_scores(self, query: str, k: int = 5) -> List[tuple[str, float]]:
        """Return top-k (file_path, similarity_score) tuples for `query`.
        Primary: TF-IDF cosine similarity. Fallback: sentence-embedding
        cosine similarity when TF-IDF top-1 < EMBEDDING_FALLBACK_THRESHOLD
        (paraphrased or out-of-domain queries). Score scales differ between
        the two backends, so treat the numeric value as ranking-only, not
        classification."""
        if self._vectorizer is None:
            raise RuntimeError("call index() first")
        q_vec = self._vectorizer.transform([_tokenize(query)])
        tfidf_scores = cosine_similarity(q_vec, self._matrix).flatten()

        if tfidf_scores.max() >= EMBEDDING_FALLBACK_THRESHOLD:
            top_idx = tfidf_scores.argsort()[::-1][:k]
            return [(self._file_paths[i], float(tfidf_scores[i])) for i in top_idx]

        emb_scores = self._embedding_scores(query)
        top_idx = emb_scores.argsort()[::-1][:k]
        return [(self._file_paths[i], float(emb_scores[i])) for i in top_idx]

    def _embedding_scores(self, query: str) -> np.ndarray:
        """Compute cosine similarity between `query`'s embedding and each
        source file's embedding. Lazily builds the file embedding matrix on
        first call — importing rag.embeddings triggers a ~80MB ONNX model
        load, so we defer it until the fallback path actually fires."""
        if self._file_embeddings is None:
            from rag.embeddings import ChromaDefaultEmbeddings
            self._embedding_fn = ChromaDefaultEmbeddings()
            self._file_embeddings = np.array(
                self._embedding_fn.embed_documents(self._raw_docs), dtype=np.float32)
        q_emb = np.array(self._embedding_fn.embed_query(query), dtype=np.float32)
        norms = (np.linalg.norm(self._file_embeddings, axis=1) * np.linalg.norm(q_emb)) + 1e-10
        return (self._file_embeddings @ q_emb) / norms
