import pandas as pd

from ml.common.features_logs import build_log_features, fit_log_vectorizers, label_log_lines


def _ts(s):
    return pd.Timestamp(f"2026-01-01 00:00:{s:02d}", tz="UTC")


def _logs_df():
    return pd.DataFrame({
        "ts": [_ts(0), _ts(15), _ts(30), _ts(15)],
        "service": ["orders", "orders", "orders", "payment"],
        "level": ["INFO", "ERROR", "INFO", "INFO"],
        "event": ["request", "downstream_error", "request", "request"],
        "message": ["request handled", "timeout calling auth", "request handled", "request handled"],
        "method": ["POST", None, "GET", "POST"],
        "path": ["/orders", None, "/orders/1", "/charge"],
        "status": [200.0, None, 200.0, 200.0],
        "latency_ms": [12.5, None, 8.1, 20.0],
    })


def test_label_log_lines_matches_service_and_time_window():
    logs_df = _logs_df()
    faults_df = pd.DataFrame({
        "fault_id": ["f1"], "service": ["orders"], "t_start": [_ts(10)], "t_end": [_ts(20)],
    })
    labels = label_log_lines(logs_df, faults_df)
    assert labels.tolist() == [0, 1, 0, 0]  # only the orders line at ts=15 falls in [10,20]


def test_build_log_features_shape_consistent_with_fit_corpus():
    logs_df = _logs_df()
    tfidf, onehot = fit_log_vectorizers(logs_df)
    matrix = build_log_features(logs_df, tfidf, onehot)
    assert matrix.shape[0] == len(logs_df)
    # unseen category/message at eval time shouldn't error (handle_unknown="ignore" / transform-only)
    new_row = pd.DataFrame({
        "ts": [_ts(40)], "service": ["auth"], "level": ["WARNING"], "event": ["chaos"],
        "message": ["chaos config set: latency_ms=500"], "method": [None], "path": [None],
        "status": [None], "latency_ms": [None],
    })
    new_matrix = build_log_features(new_row, tfidf, onehot)
    assert new_matrix.shape[0] == 1
    assert new_matrix.shape[1] == matrix.shape[1]
