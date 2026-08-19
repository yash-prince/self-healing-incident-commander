"""Train one IsolationForest per service on the clean leading baseline.

Run: python -m ml.train.train_anomaly
"""
import os

import joblib
from sklearn.ensemble import IsolationForest

from ml.common.data import load_ground_truth, load_metrics
from ml.common.db import get_connection
from ml.common.features_anomaly import metrics_to_feature_matrix
from ml.common.split import time_ordered_clean_split
from ml.config import IF_PARAMS, MODELS_DIR


def main() -> None:
    with get_connection() as conn:
        metrics_df = load_metrics(conn)
        faults_df = load_ground_truth(conn)

    splits = time_ordered_clean_split(metrics_df, faults_df)

    out_dir = os.path.join(MODELS_DIR, "anomaly")
    os.makedirs(out_dir, exist_ok=True)

    for service, (train_df, eval_df) in splits.items():
        X_train = metrics_to_feature_matrix(train_df)
        model = IsolationForest(**IF_PARAMS)
        model.fit(X_train)
        path = os.path.join(out_dir, f"{service}.joblib")
        joblib.dump(model, path)
        print(f"{service}: trained on {len(train_df)} clean windows "
              f"({len(eval_df)} windows reserved for eval) -> {path}")


if __name__ == "__main__":
    main()
