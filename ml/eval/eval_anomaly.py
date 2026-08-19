"""Evaluate the trained per-service IsolationForest models against the eval
split: window-level precision/recall/PR-AUC, an "explained FP" breakdown using
the known service call graph, and incident-level time-to-detect.

Run: python -m ml.eval.eval_anomaly
"""
import json
import os

import joblib
import numpy as np
import pandas as pd
from sklearn.metrics import average_precision_score, confusion_matrix

from ml.common.data import load_ground_truth, load_metrics
from ml.common.db import get_connection
from ml.common.features_anomaly import label_windows, metrics_to_feature_matrix
from ml.common.split import time_ordered_clean_split
from ml.config import DOWNSTREAM_IMPACT, MODELS_DIR, REPORTS_DIR, TTD_GRACE_S

REVERSE_IMPACT: dict[str, list[str]] = {}
for _src, _affected in DOWNSTREAM_IMPACT.items():
    for _aff in _affected:
        REVERSE_IMPACT.setdefault(_aff, []).append(_src)


def explained_fp_count(fp_windows_df, service: str, faults_df) -> int:
    upstream_services = REVERSE_IMPACT.get(service, [])
    if not upstream_services:
        return 0
    upstream_faults = faults_df[faults_df["service"].isin(upstream_services)]
    explained = 0
    for _, w in fp_windows_df.iterrows():
        # see time_to_detect for why window_start/window_end get normalized here
        window_start = pd.Timestamp(w["window_start"])
        window_end = pd.Timestamp(w["window_end"])
        overlap = ((upstream_faults["t_start"] < window_end) &
                   (upstream_faults["t_end"] > window_start))
        if overlap.any():
            explained += 1
    return explained


def time_to_detect(service_eval_df, fired: np.ndarray, faults_df, service: str) -> dict:
    # Stay in pandas Timestamp/Timedelta arithmetic throughout — converting a
    # tz-aware Timestamp to np.datetime64 silently drops the timezone and
    # breaks comparisons against still-tz-aware values.
    service_faults = faults_df[faults_df["service"] == service]
    detected_ttds, missed = [], 0
    window_starts = service_eval_df["window_start"].reset_index(drop=True)
    fired_series = pd.Series(fired.astype(bool)).reset_index(drop=True)
    for _, fault in service_faults.iterrows():
        # .iterrows() on a mixed-dtype row (str/UUID/Timestamp columns) coerces
        # each row to object dtype, which can hand back t_start/t_end as raw
        # numpy datetime64 scalars instead of pandas Timestamps — normalize
        # explicitly so arithmetic stays in pandas' tz-aware Timestamp path.
        t_start = pd.Timestamp(fault["t_start"])
        t_end = pd.Timestamp(fault["t_end"])
        # pd.Timedelta(seconds=N) (keyword form) hits a pandas 2.2.3 "generic
        # unit" deprecation warning when added to a microsecond-resolution
        # Timestamp (which is what these DB-sourced Timestamps are) — the
        # positional form with an explicit unit avoids it.
        horizon_end = t_end + pd.Timedelta(TTD_GRACE_S, unit="s")
        in_horizon = (window_starts >= t_start) & (window_starts <= horizon_end)
        candidates = window_starts[in_horizon & fired_series]
        if candidates.empty:
            missed += 1
        else:
            first_fire = candidates.min()
            ttd_s = (first_fire - t_start).total_seconds()
            detected_ttds.append(float(ttd_s))
    return {
        "total_incidents": len(service_faults),
        "detected": len(detected_ttds),
        "missed": missed,
        "ttd_seconds": detected_ttds,
        "ttd_median": float(np.median(detected_ttds)) if detected_ttds else None,
        "ttd_mean": float(np.mean(detected_ttds)) if detected_ttds else None,
        "ttd_p90": float(np.percentile(detected_ttds, 90)) if detected_ttds else None,
    }


def main() -> None:
    with get_connection() as conn:
        metrics_df = load_metrics(conn)
        faults_df = load_ground_truth(conn)

    splits = time_ordered_clean_split(metrics_df, faults_df)
    model_dir = os.path.join(MODELS_DIR, "anomaly")

    report = {"per_service": {}, "pooled": {}, "incidents": {}}
    all_y, all_fire, all_scores = [], [], []

    for service, (_, eval_df) in splits.items():
        model = joblib.load(os.path.join(model_dir, f"{service}.joblib"))
        X_eval = metrics_to_feature_matrix(eval_df)
        fire = (model.predict(X_eval) == -1).astype(int)
        scores = -model.decision_function(X_eval)  # higher = more anomalous
        y_eval = label_windows(eval_df, faults_df).to_numpy()

        tn, fp, fn, tp = confusion_matrix(y_eval, fire, labels=[0, 1]).ravel()
        precision = tp / (tp + fp) if (tp + fp) else 0.0
        recall = tp / (tp + fn) if (tp + fn) else 0.0
        f1 = 2 * precision * recall / (precision + recall) if (precision + recall) else 0.0
        pr_auc = average_precision_score(y_eval, scores) if y_eval.sum() > 0 else None

        fp_mask = (fire == 1) & (y_eval == 0)
        explained_fp = explained_fp_count(eval_df.loc[fp_mask], service, faults_df)

        report["per_service"][service] = {
            "windows_total": len(eval_df), "windows_anomalous": int(y_eval.sum()),
            "tp": int(tp), "fp": int(fp), "tn": int(tn), "fn": int(fn),
            "explained_fp": explained_fp, "genuine_fp": int(fp) - explained_fp,
            "precision": precision, "recall": recall, "f1": f1, "pr_auc": pr_auc,
        }
        report["incidents"][service] = time_to_detect(eval_df, fire, faults_df, service)

        all_y.extend(y_eval.tolist())
        all_fire.extend(fire.tolist())
        all_scores.extend(scores.tolist())

    tn, fp, fn, tp = confusion_matrix(all_y, all_fire, labels=[0, 1]).ravel()
    precision = tp / (tp + fp) if (tp + fp) else 0.0
    recall = tp / (tp + fn) if (tp + fn) else 0.0
    f1 = 2 * precision * recall / (precision + recall) if (precision + recall) else 0.0
    report["pooled"] = {
        "windows_total": len(all_y), "windows_anomalous": int(sum(all_y)),
        "tp": int(tp), "fp": int(fp), "tn": int(tn), "fn": int(fn),
        "precision": precision, "recall": recall, "f1": f1,
        "pr_auc": average_precision_score(all_y, all_scores) if sum(all_y) > 0 else None,
    }

    os.makedirs(REPORTS_DIR, exist_ok=True)
    out_path = os.path.join(REPORTS_DIR, "anomaly_eval.json")
    with open(out_path, "w") as f:
        json.dump(report, f, indent=2, default=str)

    print(json.dumps(report, indent=2, default=str))
    print(f"\nwrote {out_path}")


if __name__ == "__main__":
    main()
