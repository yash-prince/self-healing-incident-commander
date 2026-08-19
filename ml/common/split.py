import numpy as np
import pandas as pd


def time_ordered_clean_split(
    metrics_df: pd.DataFrame, faults_df: pd.DataFrame,
) -> dict[str, tuple[pd.DataFrame, pd.DataFrame]]:
    """Per service: train = windows before the *first* fault of the whole run
    (regardless of which service it hit — a fault on `auth` ripples into
    other services' metrics too), eval = everything from then on, faults and
    clean gaps both included. No window after that global cutoff ever enters
    training, even an "obviously clean" one — adjacent windows are
    autocorrelated (traffic phase, growing id pools), which is exactly the
    data-grouping leakage pitfall CLAUDE.md's research grounding calls out.
    """
    if faults_df.empty:
        raise ValueError("time_ordered_clean_split needs at least one ground_truth row")
    t_split = faults_df["t_start"].min()
    result = {}
    for service in metrics_df["service"].unique():
        svc_df = metrics_df[metrics_df["service"] == service]
        train_df = svc_df[svc_df["window_start"] < t_split]
        eval_df = svc_df[svc_df["window_start"] >= t_split]
        result[service] = (train_df, eval_df)
    return result


def incident_grouped_split(
    logs_df: pd.DataFrame, faults_df: pd.DataFrame,
    test_fraction: float = 0.25, seed: int = 42,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Positive (incident) lines are split by holding out whole fault_ids, so
    lines from the same incident never appear in both train and test.
    Negative (non-incident) lines are split by plain random sampling at the
    same ratio — there's no incident-specific signal in a generic line that
    could leak, so grouping them too would be overengineering.
    """
    if faults_df.empty:
        raise ValueError("incident_grouped_split needs at least one ground_truth row")
    logs_df = logs_df.reset_index(drop=True)
    rng = np.random.RandomState(seed)

    fault_ids = faults_df["fault_id"].to_numpy().copy()
    rng.shuffle(fault_ids)
    num_test_faults = max(1, round(len(fault_ids) * test_fraction))
    test_fault_ids = set(fault_ids[:num_test_faults])

    fault_id_per_row = np.full(len(logs_df), None, dtype=object)
    for _, fault in faults_df.iterrows():
        mask = ((logs_df["service"] == fault["service"]) &
                (logs_df["ts"] >= fault["t_start"]) &
                (logs_df["ts"] <= fault["t_end"])).to_numpy()
        fault_id_per_row[mask] = fault["fault_id"]

    is_positive = fault_id_per_row != None  # noqa: E711 (elementwise, not `is not None`)
    is_test = np.isin(fault_id_per_row, list(test_fault_ids))

    negative_positions = np.where(~is_positive)[0]
    rng.shuffle(negative_positions)
    num_neg_test = round(len(negative_positions) * test_fraction)
    is_test[negative_positions[:num_neg_test]] = True

    train_df = logs_df.loc[~is_test].copy()
    test_df = logs_df.loc[is_test].copy()
    return train_df, test_df
