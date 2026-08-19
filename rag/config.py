import os

EMBEDDING_MODEL = os.environ.get("EMBEDDING_MODEL", "all-MiniLM-L6-v2")

PERSIST_DIR = os.path.join(os.path.dirname(__file__), "store")
COLLECTION_NAME = "incident_commander"
RUNBOOKS_DIR = os.path.join(os.path.dirname(__file__), "runbooks")
