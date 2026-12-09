"""Non-LLM lexical overlap baseline (B_Lexical) on ViLegalVerify-50 v1.1.

Computes content-token recall of claim_text inside concatenated citation text
and maps via fixed thresholds (>=0.70 SUPPORTED, 0.35..0.70 PARTIALLY_SUPPORTED,
<0.35 NOT_SUPPORTED). Demonstrates why surface overlap fails on legal defects
(CONTRADICTED flips and INSUFFICIENT_CONTEXT).
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import UTC, datetime
from pathlib import Path
from time import perf_counter

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from experiments.verify_eval.eval_verify import compute_metrics

STOPWORDS = frozenset(
    {
        "của",
        "và",
        "các",
        "các",
        "là",
        "có",
        "được",
        "cho",
        "với",
        "tại",
        "về",
        "theo",
        "trong",
        "này",
        "đó",
        "hoặc",
        "nếu",
        "thì",
        "khi",
        "như",
        "để",
        "từ",
        "đến",
        "một",
        "những",
        "quy",
        "định",
        "sau",
        "đây",
        "việc",
        "bởi",
        "trên",
        "dưới",
        "mà",
        "cũng",
        "hay",
        "vào",
        "ra",
        "đã",
        "sẽ",
        "đang",
        "do",
        "vì",
        "nên",
        "bằng",
    }
)
TOKEN_RE = re.compile(r"[^\W_]+", re.UNICODE)


def content_tokens(text: str) -> list[str]:
    return [t for t in TOKEN_RE.findall(text.casefold()) if t not in STOPWORDS and (len(t) > 1 or t.isdecimal())]


def predict_lexical(claim: str, context: str) -> tuple[str, float]:
    c_toks = content_tokens(claim)
    if not c_toks:
        return "NOT_SUPPORTED", 0.0
    ctx_set = set(content_tokens(context))
    hits = sum(1 for t in c_toks if t in ctx_set)
    recall = hits / len(c_toks)
    if recall >= 0.70:
        return "SUPPORTED", round(recall, 4)
    if recall >= 0.35:
        return "PARTIALLY_SUPPORTED", round(recall, 4)
    return "NOT_SUPPORTED", round(recall, 4)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--dataset",
        default=str(Path(__file__).resolve().parent / "vi_legal_verify_50_v1_1.json"),
    )
    parser.add_argument(
        "--out",
        default=str(Path(__file__).resolve().parent / "results" / "b_lexical_v1_1.json"),
    )
    args = parser.parse_args()

    ds = json.loads(Path(args.dataset).read_text(encoding="utf-8"))
    records: list[dict] = []
    for case in ds["cases"]:
        t0 = perf_counter()
        full_ctx = "\n".join(c["content"] for c in case["citations"])
        pred, score = predict_lexical(case["claim_text"], full_ctx)
        elapsed_ms = (perf_counter() - t0) * 1000.0
        records.append(
            {
                "case_id": case["case_id"],
                "gold_label": case["gold_label"],
                "error_subtype": case["error_subtype"],
                "statement_type": case["statement_type"],
                "predicted_label": pred,
                "lexical_recall": score,
                "pair_labels": {c["citation_id"]: pred for c in case["citations"]},
                "correct": pred == case["gold_label"],
                "run_status": "COMPLETE",
                "overall_status": "UNVERIFIED",
                "verification_status": "UNVERIFIED",
                "content_supported": pred == "SUPPORTED",
                "quote_resolutions": [],
                "missing_conditions": [],
                "explanation": f"Lexical content-token recall={score:.4f}",
                "errors": [],
                "attempt_count": 0,
                "transient_retries": 0,
                "requested_model": "lexical-token-overlap",
                "returned_model": "lexical-token-overlap",
                "latency_ms": round(elapsed_ms, 3),
                "prompt_tokens": 0,
                "completion_tokens": 0,
                "total_tokens": 0,
                "estimated_cost_usd": 0.0,
                "gold_rationale": case["gold_rationale"],
                "claim_text": case["claim_text"],
            }
        )

    metrics = compute_metrics(records)
    payload = {
        "run_meta": {
            "run_name": "B_Lexical (Content-Token Recall Thresholds)",
            "dataset_id": ds["dataset_id"],
            "model": "lexical-token-overlap",
            "prompt_version": "lexical-v1",
            "thresholds": {"supported_min": 0.70, "partial_min": 0.35},
            "resolve_source": False,
            "completed_at": datetime.now(UTC).isoformat(),
        },
        "metrics": metrics,
        "results": records,
    }
    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    fc = metrics["five_class"]
    bs = metrics["binary_defect_strict_excl_insufficient"]
    print(
        f"B_Lexical DONE ({len(records)} cases) | Macro-F1={fc['macro_f1']:.4f} | "
        f"Acc={fc['accuracy']:.4f} | FAR={bs['far']:.4f} | FRR={bs['frr']:.4f}"
    )


if __name__ == "__main__":
    main()
