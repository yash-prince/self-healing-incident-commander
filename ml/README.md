# Layer 1: Traditional ML

Two baseline models, both trained/evaluated against `ground_truth`:

- **① Anomaly detector** — one `IsolationForest` per service (`gateway`,
  `payment`, `orders`, `auth`), trained on a clean-period baseline of
  `metrics` windows. Decides *when* the system acts.
- **② Log relevance classifier** — one shared TF-IDF+XGBoost model that scores
  `logs` lines by incident-relevance, for the future Investigator agent.

Per the project's "baseline before fancy" rule, this phase is Isolation Forest
and TF-IDF+XGBoost only — the LSTM-autoencoder and DistilBERT upgrades
mentioned in the top-level spec are deferred.

## Quickstart

```bash
docker compose up -d --build                     # full stack: traffic + collector must be live
python -m injector generate-dataset --duration-min 40 --num-faults 16 --seed 42
python -m injector list                          # confirm every row has t_end set

python -m ml.train.train_anomaly
python -m ml.train.train_log_relevance
python -m ml.eval.eval_anomaly                   # -> ml/eval/reports/anomaly_eval.json
python -m ml.eval.eval_log_relevance              # -> ml/eval/reports/log_relevance_eval.json
```

`ml/models/` (gitignored) is fully regenerable from the committed seed
(`ml/config.py::SEED`), config, and training scripts — nothing there needs to
be preserved or committed.

## Related Work

- **Isolation Forest** (Liu, Ting & Zhou, ICDM 2008) — the anomaly-detector
  baseline; unsupervised, trained only on clean-period data, no labeled
  anomalies needed at fit time.
- **"How Far Are We?"** (arXiv 2202.04301) — eval methodology pitfalls (data
  grouping/leakage, class imbalance, early detection) that directly shaped
  the split design: `ml/common/split.py::time_ordered_clean_split` uses a
  single global time cutoff (not random window shuffling, not a per-service
  cutoff) specifically to avoid leaking autocorrelated adjacent-window
  information across train/eval; `incident_grouped_split` holds out whole
  fault incidents rather than individual log lines for the same reason.
- **TF-IDF baseline for log classification** — standard baseline in the
  log-anomaly-detection literature that DeepLog (Du et al., CCS 2017)
  situates itself against; XGBoost as the baseline classifier per the
  project spec.

## Limitations

- **Environment-specific**: both models are trained on this synthetic
  topology, traffic shape, and fault taxonomy — not transferable to a
  different system without retraining.
- **Small fault taxonomy**: only 2 fault types exist (`latency`,
  `container_kill`); 5 more are documented but unimplemented
  (`injector/taxonomy.md`).
- **`container_kill` faults produce zero positive log-classifier labels
  under this baseline's label definition.** A killed container can't write
  its own log lines while dead, so "victim service's own logs during its
  fault window" — the label rule in `ml/common/features_logs.py::label_log_lines`
  — is structurally empty for every `container_kill` incident. In practice,
  ②'s positive class at this baseline is effectively `latency`-type incidents
  only. Caller-side `downstream_error` lines (e.g. `gateway` logging `"timeout
  calling orders"`) are strong incident signal for exactly this case but are
  deliberately excluded from the positive class in this baseline — a
  `target`-based label expansion is a natural v2, not built now.
- **`contamination="auto"` is miscalibrated at this sample size for ①**:
  only the first ~10 minutes of a run (reserved by `injector generate-dataset`)
  ever enters IsolationForest training per service — a deliberate anti-leakage
  tradeoff (see Related Work above), but the consequence is ~62 training
  windows per service, too few for `contamination="auto"`'s threshold formula
  to calibrate well. Verified this isn't overfitting: the trained model fires
  on ~24% of its *own* training windows (an overfit model would classify its
  own training data as normal almost by definition), and the false-positive
  eval windows have feature values well within the training data's own
  observed range, not outliers relative to it. A longer reserved baseline, or
  an explicit hand-picked `contamination` fraction instead of `"auto"`, would
  likely fix this — not more regularization, which is what overfitting would
  call for.
- **Near-trivial separability for ②**: this synthetic corpus has only ~10
  distinct log message templates, so TF-IDF on `message` alone is likely
  close to perfectly separable — a real production log corpus, with free-text
  and highly variable messages, would need masking/parsing of variable
  tokens to get a comparable feature.
- **Synthetic traffic**: day/night sinusoid + jitter, not real user load.
