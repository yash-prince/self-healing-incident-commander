import pandas as pd
import scipy.sparse
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.preprocessing import OneHotEncoder

from ml.config import TFIDF_PARAMS


def label_log_lines(logs_df: pd.DataFrame, faults_df: pd.DataFrame) -> pd.Series:
    """1 iff a log line's own service matches a fault's service AND its
    timestamp falls inside that fault's [t_start, t_end]. Caller-side
    downstream_error lines (different service, tagged via `target`) are
    deliberately excluded from the positive class — see ml/README.md Limitations.
    """
    labels = pd.Series(0, index=logs_df.index, dtype=int)
    for _, fault in faults_df.iterrows():
        same_service = logs_df["service"] == fault["service"]
        in_window = (logs_df["ts"] >= fault["t_start"]) & (logs_df["ts"] <= fault["t_end"])
        labels[same_service & in_window] = 1
    return labels


def fit_log_vectorizers(logs_df: pd.DataFrame) -> tuple[TfidfVectorizer, OneHotEncoder]:
    tfidf = TfidfVectorizer(**TFIDF_PARAMS)
    tfidf.fit(logs_df["message"].fillna(""))

    onehot = OneHotEncoder(handle_unknown="ignore")
    onehot.fit(logs_df[["level", "event", "service"]].fillna("none").astype(str))

    return tfidf, onehot


def build_log_features(
    logs_df: pd.DataFrame, tfidf: TfidfVectorizer, onehot: OneHotEncoder,
) -> scipy.sparse.csr_matrix:
    """Vectorize log lines with already-fit vectorizers (fit once on train,
    reused unchanged on eval — never refit on eval data)."""
    text_matrix = tfidf.transform(logs_df["message"].fillna(""))
    cat_matrix = onehot.transform(logs_df[["level", "event", "service"]].fillna("none").astype(str))
    numeric = logs_df[["status", "latency_ms"]].copy()
    numeric["status"] = pd.to_numeric(numeric["status"], errors="coerce").fillna(-1)
    numeric["latency_ms"] = pd.to_numeric(numeric["latency_ms"], errors="coerce").fillna(0.0)
    numeric_matrix = scipy.sparse.csr_matrix(numeric.to_numpy())
    return scipy.sparse.hstack([text_matrix, cat_matrix, numeric_matrix]).tocsr()
