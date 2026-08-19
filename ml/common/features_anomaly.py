import numpy as np
import pandas as pd

from ml.config import ANOMALY_FEATURES


def metrics_to_feature_matrix(metrics_df: pd.DataFrame) -> np.ndarray:
    """(service, window) rows -> raw feature matrix. request_count is kept
    untransformed (a killed service reports request_count=0 with a *clean*
    error_rate=0.0, so request_count is the only feature that catches a total
    outage). latency_*_ms are NaN exactly when request_count=0 -> filled with
    0.0, safe because request_count=0 already flags "no data" on its own axis.
    """
    return metrics_df[ANOMALY_FEATURES].fillna(0.0).to_numpy()


def label_windows(metrics_df: pd.DataFrame, faults_df: pd.DataFrame) -> pd.Series:
    """1 iff a (service, window) row overlaps a ground_truth fault for that
    exact service."""
    labels = pd.Series(0, index=metrics_df.index, dtype=int)
    for _, fault in faults_df.iterrows():
        same_service = metrics_df["service"] == fault["service"]
        overlaps = (metrics_df["window_start"] < fault["t_end"]) & \
                   (metrics_df["window_end"] > fault["t_start"])
        labels[same_service & overlaps] = 1
    return labels
