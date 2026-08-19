"""Shared ML config. Imported identically by train/ and eval/ scripts so
hyperparameters and the random seed can never drift between training and
evaluation of the same model.
"""
import os

DATABASE_URL = os.environ.get(
    "DATABASE_URL", "postgresql://incident:incident@localhost:5432/incidents")

SEED = 42

# --- Anomaly detector (Isolation Forest, one per service) ---
ANOMALY_FEATURES = [
    "request_count", "error_count", "error_rate",
    "latency_avg_ms", "latency_p50_ms", "latency_p95_ms",
]
IF_PARAMS = {"contamination": "auto", "random_state": SEED}
TTD_GRACE_S = 60  # how long after a fault's t_end we still count a first-fire as "detected"

# A fault on `service` is expected to also produce error/latency noise at
# every service in DOWNSTREAM_IMPACT[service], because they call it directly
# or indirectly. Used to separate "explained" cascading false positives from
# genuine false alarms in the anomaly-detector eval report.
DOWNSTREAM_IMPACT = {
    "auth": ["gateway", "payment", "orders"],
    "payment": ["gateway"],
    "orders": ["gateway"],
    "gateway": [],
}

# --- Log relevance classifier (TF-IDF + XGBoost, one shared model) ---
TFIDF_PARAMS = {"ngram_range": (1, 2), "max_features": 2000, "min_df": 2}
XGB_PARAMS = {"random_state": SEED, "eval_metric": "logloss"}
LOG_TEST_FRACTION = 0.25
RECALL_AT_K = (10, 20)

MODELS_DIR = os.path.join(os.path.dirname(__file__), "models")
REPORTS_DIR = os.path.join(os.path.dirname(__file__), "eval", "reports")
