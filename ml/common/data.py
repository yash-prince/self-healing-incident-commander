import pandas as pd
import psycopg


def load_metrics(conn: psycopg.Connection) -> pd.DataFrame:
    return pd.read_sql(
        """SELECT window_start, window_end, service, request_count, error_count,
                  error_rate, latency_avg_ms, latency_p50_ms, latency_p95_ms
           FROM metrics ORDER BY window_start""",
        conn)


def load_logs(conn: psycopg.Connection) -> pd.DataFrame:
    return pd.read_sql(
        """SELECT ts, service, level, event, message, method, path, status, latency_ms
           FROM logs ORDER BY ts""",
        conn)


def load_ground_truth(conn: psycopg.Connection) -> pd.DataFrame:
    df = pd.read_sql(
        """SELECT fault_id, type, service, file, expected_signature, t_start, t_end
           FROM ground_truth ORDER BY t_start""",
        conn)
    if df["t_end"].isna().any():
        missing = df.loc[df["t_end"].isna(), "fault_id"].tolist()
        raise ValueError(
            f"ground_truth has {len(missing)} row(s) with t_end IS NULL "
            f"(still-active or crashed faults): {missing}. "
            "Resolve these (wait for them to finish, or fix/delete the rows) "
            "before training or evaluating.")
    return df
