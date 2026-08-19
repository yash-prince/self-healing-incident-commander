"""Ingest seed runbooks into the local Chroma vector store.

Run: python -m rag.ingest

Phase 5's Scribe adds postmortems into the SAME collection later
(doc_type="postmortem") — no changes needed here for that.
"""
import glob
import os

from langchain_chroma import Chroma
from langchain_core.documents import Document
from rag.config import COLLECTION_NAME, PERSIST_DIR, RUNBOOKS_DIR
from rag.embeddings import ChromaDefaultEmbeddings

# filename (without .md) -> fault_type metadata; None means "no specific fault type"
FAULT_TYPE_BY_STEM = {"container_kill": "container_kill", "latency": "latency", "unclassified": None}


def get_embeddings() -> ChromaDefaultEmbeddings:
    return ChromaDefaultEmbeddings()


def load_runbook_documents() -> list[Document]:
    docs = []
    for path in sorted(glob.glob(os.path.join(RUNBOOKS_DIR, "*.md"))):
        stem = os.path.splitext(os.path.basename(path))[0]
        with open(path) as f:
            content = f.read()
        docs.append(Document(
            page_content=content,
            metadata={"doc_type": "runbook", "fault_type": FAULT_TYPE_BY_STEM.get(stem),
                      "service": None, "source_path": path},
        ))
    return docs


def main() -> None:
    docs = load_runbook_documents()
    store = Chroma(collection_name=COLLECTION_NAME, embedding_function=get_embeddings(),
                   persist_directory=PERSIST_DIR)
    ids = [doc.metadata["source_path"] for doc in docs]  # deterministic -> re-ingest overwrites
    store.add_documents(docs, ids=ids)
    print(f"ingested {len(docs)} runbooks into {PERSIST_DIR} (collection={COLLECTION_NAME})")


def ingest_postmortem(*, incident_id: str, service: str, content: str) -> str:
    """Called by Scribe: adds this incident's postmortem into the same Chroma
    collection the Investigator queries via retrieve_similar_incidents — the
    "flywheel" per CLAUDE.md §2. Returns the doc id it was stored under."""
    store = Chroma(collection_name=COLLECTION_NAME, embedding_function=get_embeddings(),
                   persist_directory=PERSIST_DIR)
    doc_id = f"postmortem-{incident_id}"
    doc = Document(
        page_content=content,
        metadata={"doc_type": "postmortem", "fault_type": None,
                  "service": service, "source_path": doc_id},
    )
    store.add_documents([doc], ids=[doc_id])
    return doc_id


if __name__ == "__main__":
    main()
