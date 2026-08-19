"""Evaluate the trained log-relevance classifier: precision/recall/PR-AUC on
held-out lines, plus Recall@K per held-out incident (ranking all log lines —
every service — active during that incident's window, closer to the
Investigator's actual "rank these log lines" use case than plain classification).

Run: python -m ml.eval.eval_log_relevance
"""
import json
import os

import joblib
import numpy as np
from sklearn.metrics import average_precision_score, confusion_matrix

from ml.common.data import load_ground_truth, load_logs
from ml.common.db import get_connection
from ml.common.features_logs import build_log_features, label_log_lines
from ml.common.split import incident_grouped_split
from ml.config import LOG_TEST_FRACTION, MODELS_DIR, RECALL_AT_K, REPORTS_DIR, SEED


def held_out_incidents(test_df, faults_df):
    """A fault_id is 'held out' iff its positive lines landed in test_df —
    incident_grouped_split guarantees they're either ALL there or none."""
    held_out = []
    for _, fault in faults_df.iterrows():
        mask = (test_df["service"] == fault["service"]) & \
               (test_df["ts"] >= fault["t_start"]) & (test_df["ts"] <= fault["t_end"])
        if mask.any():
            held_out.append(fault)
    return held_out


def recall_at_k_for_incident(fault, logs_df, tfidf, onehot, model, ks) -> dict:
    window = logs_df[(logs_df["ts"] >= fault["t_start"]) & (logs_df["ts"] <= fault["t_end"])]
    if window.empty:
        return {f"recall_at_{k}": None for k in ks} | {"total_relevant": 0}
    relevant = (window["service"] == fault["service"]).to_numpy()
    total_relevant = int(relevant.sum())
    if total_relevant == 0:
        return {f"recall_at_{k}": None for k in ks} | {"total_relevant": 0}

    scores = model.predict_proba(build_log_features(window, tfidf, onehot))[:, 1]
    ranked_relevant = relevant[np.argsort(-scores)]

    result = {"total_relevant": total_relevant}
    for k in ks:
        top_k = ranked_relevant[:k]
        result[f"recall_at_{k}"] = float(top_k.sum() / total_relevant)
    return result


def main() -> None:
    with get_connection() as conn:
        logs_df = load_logs(conn)
        faults_df = load_ground_truth(conn)

    train_df, test_df = incident_grouped_split(
        logs_df, faults_df, test_fraction=LOG_TEST_FRACTION, seed=SEED)

    bundle = joblib.load(os.path.join(MODELS_DIR, "log_relevance", "model.joblib"))
    tfidf, onehot, model = bundle["tfidf"], bundle["onehot"], bundle["model"]

    y_test = label_log_lines(test_df, faults_df).to_numpy()
    X_test = build_log_features(test_df, tfidf, onehot)
    y_pred = model.predict(X_test)
    y_proba = model.predict_proba(X_test)[:, 1]

    tn, fp, fn, tp = confusion_matrix(y_test, y_pred, labels=[0, 1]).ravel()
    precision = tp / (tp + fp) if (tp + fp) else 0.0
    recall = tp / (tp + fn) if (tp + fn) else 0.0
    f1 = 2 * precision * recall / (precision + recall) if (precision + recall) else 0.0

    report = {
        "classification": {
            "lines_total": len(test_df), "lines_relevant": int(y_test.sum()),
            "tp": int(tp), "fp": int(fp), "tn": int(tn), "fn": int(fn),
            "precision": precision, "recall": recall, "f1": f1,
            "pr_auc": average_precision_score(y_test, y_proba) if y_test.sum() > 0 else None,
        },
        "recall_at_k": {},
    }

    incidents = held_out_incidents(test_df, faults_df)
    per_incident = [
        recall_at_k_for_incident(fault, logs_df, tfidf, onehot, model, RECALL_AT_K)
        for fault in incidents
    ]
    report["recall_at_k"]["num_held_out_incidents"] = len(incidents)
    report["recall_at_k"]["per_incident"] = [
        {"fault_id": f["fault_id"], **r} for f, r in zip(incidents, per_incident)
    ]
    for k in RECALL_AT_K:
        values = [r[f"recall_at_{k}"] for r in per_incident if r[f"recall_at_{k}"] is not None]
        report["recall_at_k"][f"mean_recall_at_{k}"] = float(np.mean(values)) if values else None

    os.makedirs(REPORTS_DIR, exist_ok=True)
    out_path = os.path.join(REPORTS_DIR, "log_relevance_eval.json")
    with open(out_path, "w") as f:
        json.dump(report, f, indent=2, default=str)

    print(json.dumps(report, indent=2, default=str))
    print(f"\nwrote {out_path}")


if __name__ == "__main__":
    main()
