"""Eval script for file-relevance predictor ③.

Metric: recall@k (k=5, k=10) — fraction of faults where the true buggy file
appears in the top-k predictions.

Run: python -m ml.file_predictor.eval

Grounding: BugLocator (Zhou et al., ICSE 2012) uses recall@k as the primary
metric; Agentless (arXiv 2407.01489) validates the predictor→fix split.
"""
import json
from pathlib import Path

from ml.file_predictor.predictor import FileRelevancePredictor

# (error_signature_query, ground_truth_file)  — derived from injector/taxonomy.md
FAULT_SIGNATURES = [
    (
        "bad_timeout",
        "httpx TimeoutException timeout calling auth verify_token AsyncClient",
        "services/payment/app.py",
    ),
    (
        "flipped_comparison",
        "amount must be positive 400 charge rejected flipped comparison",
        "services/payment/app.py",
    ),
    (
        "wrong_dict_key",
        "KeyError ttl PROCESSOR_CONFIG unhandled charge processor",
        "services/payment/app.py",
    ),
    (
        "removed_null_check",
        "AttributeError NoneType lower idempotency_key charge null check",
        "services/payment/app.py",
    ),
    (
        "orders_empty_check_flipped",
        "orders POST 400 valid non-empty items empty check condition flipped",
        "services/orders/app.py",
    ),
    (
        "gateway_status_check_flipped",
        "gateway checkout forwards payment success status_code comparison flipped",
        "services/gateway/app.py",
    ),
    (
        "auth_verify_flipped",
        "auth verify 401 valid tok_ tokens startswith condition flipped",
        "services/auth/app.py",
    ),
]


def recall_at_k(predictor: FileRelevancePredictor, k: int) -> float:
    hits = 0
    for _, query, target in FAULT_SIGNATURES:
        preds = predictor.predict(query, k=k)
        if target in preds:
            hits += 1
    return hits / len(FAULT_SIGNATURES)


def main() -> None:
    p = FileRelevancePredictor()
    p.index()

    print(f"Indexed {len(p._file_paths)} files under services/\n")
    print("Per-fault results (k=5):")
    for fault_type, query, target in FAULT_SIGNATURES:
        top5 = p.predict(query, k=5)
        hit = target in top5
        rank = top5.index(target) + 1 if hit else None
        print(f"  {fault_type:<22} {'HIT' if hit else 'MISS'}"
              + (f" (rank {rank})" if hit else f"  — not in top-5, got {top5[:3]}"))

    print()
    results = {}
    # recall@1 is the honest metric on this small corpus — recall@5 and @10
    # trivially hit 100% because the corpus is smaller than k. Kept because
    # BugLocator (Zhou 2012) reports both.
    for k in [1, 5, 10]:
        r = recall_at_k(p, k)
        results[f"recall@{k}"] = round(r, 4)
        print(f"recall@{k:<3} = {r:.2%}  ({int(r * len(FAULT_SIGNATURES))}/{len(FAULT_SIGNATURES)} faults)")

    report_path = Path(__file__).parent / "eval_report.json"
    report_path.write_text(json.dumps({
        "n_faults": len(FAULT_SIGNATURES),
        "n_files_indexed": len(p._file_paths),
        **results,
    }, indent=2))
    print(f"\nReport saved to {report_path}")


if __name__ == "__main__":
    main()
