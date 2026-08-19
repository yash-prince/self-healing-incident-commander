import pandas as pd
import pytest

from ml.common.split import incident_grouped_split, time_ordered_clean_split


def _ts(s):
    return pd.Timestamp(f"2026-01-01 00:{s // 60:02d}:{s % 60:02d}", tz="UTC")


def test_time_ordered_clean_split_uses_single_global_cutoff_across_services():
    metrics_df = pd.DataFrame({
        "service": ["orders", "orders", "orders", "payment", "payment", "payment"],
        "window_start": [_ts(0), _ts(100), _ts(200), _ts(0), _ts(100), _ts(200)],
    })
    # global first fault is on payment at t=150 -> T_split=150, applies to BOTH services
    faults_df = pd.DataFrame({
        "fault_id": ["f1", "f2"],
        "service": ["payment", "orders"],
        "t_start": [_ts(150), _ts(300)],
        "t_end": [_ts(160), _ts(310)],
    })
    splits = time_ordered_clean_split(metrics_df, faults_df)

    orders_train, orders_eval = splits["orders"]
    assert orders_train["window_start"].tolist() == [_ts(0), _ts(100)]
    assert orders_eval["window_start"].tolist() == [_ts(200)]

    payment_train, payment_eval = splits["payment"]
    # even though payment's OWN fault is at t=150, the cutoff is the run-wide
    # earliest fault (also t=150 here) -> payment's t=100 window still trains,
    # its t=200 window (after the cutoff) does not, regardless of which
    # service's fault actually defined the cutoff
    assert payment_train["window_start"].tolist() == [_ts(0), _ts(100)]
    assert payment_eval["window_start"].tolist() == [_ts(200)]


def test_time_ordered_clean_split_requires_at_least_one_fault():
    metrics_df = pd.DataFrame({"service": ["orders"], "window_start": [_ts(0)]})
    with pytest.raises(ValueError):
        time_ordered_clean_split(metrics_df, pd.DataFrame(columns=["t_start"]))


def _incident_logs_and_faults():
    faults_df = pd.DataFrame({
        "fault_id": ["f1", "f2", "f3", "f4"],
        "service": ["orders", "payment", "orders", "auth"],
        "t_start": [_ts(0), _ts(100), _ts(200), _ts(300)],
        "t_end": [_ts(10), _ts(110), _ts(210), _ts(310)],
    })
    rows = []
    for fid, svc, start in zip(faults_df["fault_id"], faults_df["service"], faults_df["t_start"]):
        for i in range(5):  # 5 positive lines per incident
            rows.append({"ts": start + pd.Timedelta(i, unit="s"), "service": svc,
                         "message": f"error during {fid}"})
    for i in range(40):  # 40 negative (non-incident) lines
        rows.append({"ts": _ts(1000 + i), "service": "gateway", "message": "request handled"})
    logs_df = pd.DataFrame(rows)
    return logs_df, faults_df


def test_incident_grouped_split_never_splits_one_incidents_lines_across_both_sides():
    logs_df, faults_df = _incident_logs_and_faults()
    train_df, test_df = incident_grouped_split(logs_df, faults_df, test_fraction=0.25, seed=7)

    assert len(train_df) + len(test_df) == len(logs_df)
    assert set(train_df.index).isdisjoint(set(test_df.index))

    # Recover which fault_id each row's message encodes (test fixture trick)
    def fault_ids_in(df):
        return {msg.split()[-1] for msg in df["message"] if msg.startswith("error during")}

    train_faults = fault_ids_in(train_df)
    test_faults = fault_ids_in(test_df)
    assert train_faults.isdisjoint(test_faults), (
        "a fault's positive lines leaked across both train and test")

    # both splits should have some negative (non-incident) rows too
    assert (train_df["message"] == "request handled").any()
    assert (test_df["message"] == "request handled").any()


def test_incident_grouped_split_requires_at_least_one_fault():
    logs_df = pd.DataFrame({"ts": [_ts(0)], "service": ["orders"], "message": ["x"]})
    with pytest.raises(ValueError):
        incident_grouped_split(logs_df, pd.DataFrame(columns=["fault_id"]))
