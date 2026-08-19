import numpy as np
import pandas as pd
import pytest

from ml.common.features_anomaly import label_windows, metrics_to_feature_matrix


def _ts(s):
    return pd.Timestamp(f"2026-01-01 00:00:{s:02d}", tz="UTC")


def test_metrics_to_feature_matrix_keeps_request_count_raw_and_fills_nan_latency():
    df = pd.DataFrame({
        "request_count": [0, 12],
        "error_count": [0, 1],
        "error_rate": [0.0, 0.08],
        "latency_avg_ms": [np.nan, 5.2],
        "latency_p50_ms": [np.nan, 4.9],
        "latency_p95_ms": [np.nan, 9.1],
    })
    matrix = metrics_to_feature_matrix(df)
    assert matrix.shape == (2, 6)
    # killed-service row: request_count stays 0 (not dropped/normalized away), NaNs -> 0.0
    assert matrix[0].tolist() == [0, 0, 0.0, 0.0, 0.0, 0.0]
    assert matrix[1][0] == 12


def test_label_windows_flags_only_overlapping_same_service_rows():
    metrics_df = pd.DataFrame({
        "service": ["orders", "orders", "orders", "payment"],
        "window_start": [_ts(0), _ts(10), _ts(20), _ts(10)],
        "window_end": [_ts(10), _ts(20), _ts(30), _ts(20)],
    })
    faults_df = pd.DataFrame({
        "fault_id": ["f1"],
        "service": ["orders"],
        "t_start": [_ts(15)],
        "t_end": [_ts(25)],
    })
    labels = label_windows(metrics_df, faults_df)
    # window [0,10) ends before fault starts at 15 -> clean
    assert labels.iloc[0] == 0
    # window [10,20) overlaps [15,25) -> anomalous
    assert labels.iloc[1] == 1
    # window [20,30) overlaps [15,25) -> anomalous
    assert labels.iloc[2] == 1
    # payment window [10,20) overlaps in time but wrong service -> clean
    assert labels.iloc[3] == 0


def test_label_windows_all_clean_when_no_faults():
    metrics_df = pd.DataFrame({
        "service": ["orders"], "window_start": [_ts(0)], "window_end": [_ts(10)],
    })
    faults_df = pd.DataFrame(columns=["fault_id", "service", "t_start", "t_end"])
    labels = label_windows(metrics_df, faults_df)
    assert labels.tolist() == [0]
