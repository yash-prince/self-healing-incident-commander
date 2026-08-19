import os

DATABASE_URL = os.environ.get(
    "DATABASE_URL", "postgresql://incident:incident@localhost:5432/incidents")

CHAT_MODEL = os.environ.get("CHAT_MODEL", "claude-haiku-4-5")

MAX_INVESTIGATION_ITERATIONS = 5
CONFIDENCE_THRESHOLD = 0.7

# Fix agent (Reflexion loop) — CLAUDE.md §2 spec: retry <= N, then escalate.
MAX_FIX_ITERATIONS = 3

# Detector loop (commander/detector.py)
POLL_S = 10          # matches metrics WINDOW_S
COOLDOWN_S = 60       # > longest fault duration (45s) so an ongoing fault doesn't
                       # re-fire on every window; < typical inter-fault gap (45-90s)
                       # so a genuinely new fault still fires fresh

SERVICES = ["gateway", "payment", "orders", "auth"]

# Repo root, for locating ml/models/anomaly/<service>.joblib etc.
REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
