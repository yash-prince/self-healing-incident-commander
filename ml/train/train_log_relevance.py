"""Train one shared TF-IDF+XGBoost log-relevance classifier on the train
split of incident-grouped log lines (test-incident lines are never touched
here, including for fitting the TF-IDF vocabulary).

Run: python -m ml.train.train_log_relevance
"""
import os

import joblib
from xgboost import XGBClassifier

from ml.common.data import load_ground_truth, load_logs
from ml.common.db import get_connection
from ml.common.features_logs import build_log_features, fit_log_vectorizers, label_log_lines
from ml.common.split import incident_grouped_split
from ml.config import LOG_TEST_FRACTION, MODELS_DIR, SEED, XGB_PARAMS


def main() -> None:
    with get_connection() as conn:
        logs_df = load_logs(conn)
        faults_df = load_ground_truth(conn)

    train_df, test_df = incident_grouped_split(
        logs_df, faults_df, test_fraction=LOG_TEST_FRACTION, seed=SEED)

    y_train = label_log_lines(train_df, faults_df)
    tfidf, onehot = fit_log_vectorizers(train_df)
    X_train = build_log_features(train_df, tfidf, onehot)

    model = XGBClassifier(**XGB_PARAMS)
    model.fit(X_train, y_train)

    out_dir = os.path.join(MODELS_DIR, "log_relevance")
    os.makedirs(out_dir, exist_ok=True)
    path = os.path.join(out_dir, "model.joblib")
    joblib.dump({"tfidf": tfidf, "onehot": onehot, "model": model}, path)

    print(f"trained on {len(train_df)} log lines ({y_train.sum()} incident-relevant), "
          f"{len(test_df)} lines reserved for eval -> {path}")


if __name__ == "__main__":
    main()
