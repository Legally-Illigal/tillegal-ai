"""Offline analysis of Baseline B0 outputs through the real `propose_recovery()` policy.

Reads `experiments/verify_eval/results/b0_baseline_flash_lite.json` and
`experiments/verify_eval/vi_legal_verify_50.json`, reconstructs the minimal
`VerificationReport` fields consumed by `propose_recovery()`, and reports
`gold_label x recovery_action` + reason breakdown. Zero API calls.
"""

from __future__ import annotations

import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.applications.tillegal.agents.verify.recovery_policy import propose_recovery

DIR = Path(__file__).resolve().parent
B0_PATH = DIR / "results" / "b0_baseline_flash_lite.json"
DS_PATH = DIR / "vi_legal_verify_50.json"

LABELS = (
    "SUPPORTED",
    "CONTRADICTED",
    "PARTIALLY_SUPPORTED",
    "NOT_SUPPORTED",
    "INSUFFICIENT_CONTEXT",
)
ACTIONS = ("SEARCH_MORE", "REVISE_DRAFT", "RETRY_VERIFY", "STOP")


def reconstruct_report(rec: dict) -> dict:
    """Reconstruct the minimal `verify-v1` report shape consumed by `propose_recovery()`."""
    is_app = rec["statement_type"] == "application"
    applicability = (
        {"outcome": "UNKNOWN", "reason_codes": ["USER_FACTS_NOT_INDEPENDENTLY_VERIFIED"], "proof_ids": []}
        if is_app
        else {"outcome": "NOT_APPLICABLE", "reason_codes": ["SOURCE_STATEMENT"], "proof_ids": []}
    )

    pairs: dict[str, dict] = {}
    pair_labels = rec.get("pair_labels") or {}
    missing_conds = rec.get("missing_conditions") or []
    for rid, lbl in pair_labels.items():
        sem = None
        if lbl is not None:
            sem = {
                "label": lbl,
                "missing_conditions": missing_conds if len(pair_labels) == 1 else [],
            }
        pairs[rid] = {"semantic": sem}

    joint = None
    if len(pair_labels) > 1 and rec["predicted_label"] is not None:
        joint = {
            "label": rec["predicted_label"],
            "missing_conditions": missing_conds,
        }

    # Only report-level errors (not semantic_meta degraded codes)
    report_errors = [e for e in rec.get("errors", []) if e.get("stage") != "semantic_meta"]

    return {
        "schema_version": "verify-v1",
        "errors": report_errors,
        "claim_reports": [
            {
                "claim_id": "C1",
                "original_citation_ids": list(pair_labels.keys()),
                "verification_status": rec["verification_status"],
                "errors": report_errors,
                "dimensions": {"applicability": applicability},
                "pairs": pairs,
                "joint": joint,
            }
        ],
    }


def main() -> None:
    b0 = json.loads(B0_PATH.read_text(encoding="utf-8"))
    results = b0["results"]

    matrix: dict[str, dict[str, int]] = {lbl: {a: 0 for a in ACTIONS} for lbl in LABELS}
    reasons_by_label: dict[str, Counter] = defaultdict(Counter)
    per_case_details: list[dict] = []

    for rec in results:
        report = reconstruct_report(rec)
        action = propose_recovery(report)
        gl = rec["gold_label"]
        matrix[gl][action.action] += 1
        reasons_by_label[gl][f"{action.action}:{action.reason}"] += 1
        per_case_details.append(
            {
                "case_id": rec["case_id"],
                "gold_label": gl,
                "error_subtype": rec["error_subtype"],
                "predicted_label": rec["predicted_label"],
                "missing_conditions_count": len(rec.get("missing_conditions") or []),
                "action": action.action,
                "reason": action.reason,
            }
        )

    out = {
        "total_cases": len(results),
        "matrix_gold_x_action": matrix,
        "reasons_by_gold_label": {k: dict(v) for k, v in reasons_by_label.items()},
        "details_insufficient_and_partial": [
            d for d in per_case_details if d["gold_label"] in {"INSUFFICIENT_CONTEXT", "PARTIALLY_SUPPORTED"}
        ],
    }
    print(json.dumps(out, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
