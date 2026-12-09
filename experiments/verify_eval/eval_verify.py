"""Reproducible evaluation harness for Tillegal VerifyAgent on ViLegalVerify-50.

Invokes the real production `VerifyAgent` (live `GeminiSemanticVerifier` +
`BudgetedGeminiCompletion`), passing 100% native `(summary, carrier)` inputs
validated through `adapt_search()`, `adapt_judge()`, `SummaryAgent` (`render_draft`),
and `bind_native()`. Never modifies production code and never prints secrets.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import os
import sys
from collections import Counter
from datetime import UTC, date, datetime
from pathlib import Path
from time import perf_counter
from uuid import UUID, uuid4

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from dotenv import load_dotenv
from pydantic import SecretStr

from src.applications.tillegal.agents.judge.adapter import NativeJudgeResult, adapt_search
from src.applications.tillegal.agents.query.agent import understand
from src.applications.tillegal.agents.response.adapter import adapt_judge
from src.applications.tillegal.agents.response.agent import FixtureSummaryProvider, SummaryAgent
from src.applications.tillegal.agents.search.agent import SearchOptions, _finish
from src.applications.tillegal.agents.verify.adapter import bind_native
from src.applications.tillegal.agents.verify.agent import VerifyAgent
from src.applications.tillegal.agents.verify.context import ContextBuilder
from src.applications.tillegal.agents.verify.contracts import VerifyLimits
from src.applications.tillegal.agents.verify.semantic import GeminiSemanticVerifier
from src.applications.tillegal.retrieval.contracts import (
    IndexIdentity,
    RetrievalMode,
    RetrievalRequest,
    RetrievalResponse,
    UnifiedEvidence,
)
from src.framework.llm.providers.gemini_budgeted import BudgetedGeminiCompletion, GenerationBudget

LABELS = (
    "SUPPORTED",
    "CONTRADICTED",
    "PARTIALLY_SUPPORTED",
    "NOT_SUPPORTED",
    "INSUFFICIENT_CONTEXT",
)
DEFECTIVE_LABELS = frozenset({"CONTRADICTED", "PARTIALLY_SUPPORTED", "NOT_SUPPORTED"})
NON_SUPPORTED_LABELS = frozenset({"CONTRADICTED", "PARTIALLY_SUPPORTED", "NOT_SUPPORTED", "INSUFFICIENT_CONTEXT"})
TRANSIENT_CODES = frozenset(
    {
        "GEMINI_TOKEN_PREFLIGHT_FAILED",
        "GEMINI_SERVICE_UNAVAILABLE",
        "GEMINI_RATE_LIMITED",
        "GEMINI_HTTP_429",
        "GEMINI_HTTP_503",
    }
)
AS_OF_DATE = date(2026, 12, 1)


def _parse_date(val: str | None) -> date | None:
    return date.fromisoformat(val) if val else None


def build_native_bundle(case: dict) -> tuple[dict, NativeJudgeResult, dict[str, str]]:
    """Convert a ViLegalVerify-50 case into a 100% native (summary, carrier) pair."""
    question = case["question"]
    plan = understand(question)
    if not plan.get("issues"):
        plan["issues"] = [question]
    plan["search_objectives"] = [
        {"query_index": i, "issue_indices": [0]} for i in range(len(plan["subqueries"]))
    ]
    if case["statement_type"] == "application":
        plan["facts"] = [{"text": f, "source_quote": f} for f in case["supplied_facts"]]

    options = SearchOptions(
        mode=RetrievalMode.BM25,
        top_k=5,
        as_of_date=AS_OF_DATE,
        allowed_usage_policies=("EXPERIMENTAL_ONLY",),
    )
    req = RetrievalRequest(
        query=plan["subqueries"][0]["text"],
        mode=RetrievalMode.BM25,
        top_k=5,
        as_of_date=AS_OF_DATE,
        allowed_usage_policies=("EXPERIMENTAL_ONLY",),
    )

    evidences: list[UnifiedEvidence] = []
    for rank, cit in enumerate(case["citations"], start=1):
        evidences.append(
            UnifiedEvidence(
                retrieval_chunk_id=UUID(cit["chunk_id"]),
                source_document_id=UUID(cit["document_id"]),
                document_structure_id=UUID(cit["document_structure_id"]),
                chunk_key=f"vlv-{case['case_id']}-{cit['citation_id']}",
                content=cit["content"],
                content_sha256=cit["content_sha256"],
                hash_check="MATCHED_STORED",
                rank=rank,
                raw_score=round(10.0 - rank * 0.5, 2),
                score_kind="BM25",
                retrieval_method=RetrievalMode.BM25,
                node_id=cit["node_id"],
                block_id=None,
                chunk_type="provision",
                start_offset=0,
                end_offset=len(cit["content"]),
                chunk_metadata={"passage_id": cit["passage_id"]},
                source_id="vbpl",
                source_record_id=cit["document_id"],
                source_snapshot_id=cit["source_snapshot_id"],
                title=cit["title"],
                source_url=cit["source_url"],
                language="vi",
                issued_on=_parse_date(cit["issued_on"]),
                effective_from=_parse_date(cit["effective_from"]),
                effective_to=_parse_date(cit["effective_to"]),
                effect_status_reported=cit["effect_status_reported"],
                usage_policy="EXPERIMENTAL_ONLY",
                source_metadata={},
            )
        )

    now = datetime(2026, 12, 1, 0, 0, 0, tzinfo=UTC)
    index_id = IndexIdentity(
        id=UUID("00000000-0000-4000-8000-000000000001"),
        index_name="bm25-legal-vi",
        index_version="1",
        status="READY",
        updated_at=now,
    )

    reqs = tuple(
        RetrievalRequest(
            query=sq["text"],
            mode=RetrievalMode.BM25,
            top_k=5,
            as_of_date=AS_OF_DATE,
            allowed_usage_policies=("EXPERIMENTAL_ONLY",),
        )
        for sq in plan["subqueries"]
    )
    resps = tuple(
        RetrievalResponse(
            request_id=uuid4(),
            query=r.query,
            query_used=r.query,
            mode=RetrievalMode.BM25,
            top_k=5,
            as_of_date=AS_OF_DATE,
            allowed_usage_policies=("EXPERIMENTAL_ONLY",),
            selected_index_name="bm25-legal-vi",
            index=index_id,
            status="OK" if idx == 0 else "NO_MATCH",
            evidence=tuple(evidences) if idx == 0 else (),
            warnings=(),
            error=None,
            retrieved_at=now,
        )
        for idx, r in enumerate(reqs)
    )
    search_state = _finish(plan, reqs, resps, total=len(reqs), calls=len(reqs))

    request_id = f"vlv-{case['case_id']}-{uuid4().hex[:8]}"
    adapted = adapt_search(
        search_state,
        request_id=request_id,
        options=options,
        search_rounds_completed=1,
        query_history=["Q1"],
        query_text_history=[sq["text"] for sq in plan["subqueries"]],
    )

    # Map chunk_id -> evidence_id preserving case citation order
    chunk_to_eid = {
        str(item["native"]["retrieval_chunk_id"]): eid
        for eid, item in adapted.evidence_map.items()
    }
    ordered_eids = [chunk_to_eid[cit["chunk_id"]] for cit in case["citations"]]

    judge_result = {
        "status": "SUFFICIENT",
        "issue_checks": [
            {"issue_id": iid, "evidence_ids": ordered_eids, "coverage": "full"}
            for iid in adapted.issue_map
        ],
        "missing_items": [],
        "next_queries": [],
        "usable_evidence_ids": ordered_eids,
        "explanation": "Evaluation harness native carrier.",
        "error_code": None,
    }
    carrier = NativeJudgeResult(adapted, judge_result, {})
    native = adapt_judge(carrier, stop_reason="judge_sufficient", draft_version=1)

    model_output = {
        "units": [
            {
                "text": case["claim_text"],
                "issue_ids": [native["query_plan"]["issues"][0]["issue_id"]],
                "evidence_ids": ordered_eids,
                "statement_type": case["statement_type"],
            }
        ],
        "limitations": [],
        "abstain": False,
    }
    summary = SummaryAgent(FixtureSummaryProvider(model_output)).summarize(native)
    if summary.get("status") != "DRAFT_UNVERIFIED":
        raise RuntimeError(f"SummaryAgent failed on {case['case_id']}: {summary.get('error')}")

    # Strict native intake check (zero bypass)
    bind_native(summary, carrier)

    eid_to_cit_id = {c["evidence_id"]: c["citation_id"] for c in summary["citations"]}
    return summary, carrier, eid_to_cit_id


def extract_case_record(case: dict, report: dict, elapsed_ms: float, *, transient_retries: int = 0) -> dict:
    claim_reports = report.get("claim_reports", [])
    cr = claim_reports[0] if claim_reports else {}
    pairs = cr.get("pairs", {})
    pair_labels: dict[str, str | None] = {}
    quote_resolutions: list[dict] = []
    missing_conditions: list[str] = []

    for rid, pdata in pairs.items():
        sem = pdata.get("semantic")
        pair_labels[rid] = sem.get("label") if isinstance(sem, dict) else None
        if isinstance(sem, dict):
            for q in sem.get("quotes", []):
                quote_resolutions.append(
                    {"scope": rid, "resolution": q.get("resolution"), "quote_len": len(q.get("quote", ""))}
                )
            missing_conditions.extend(sem.get("missing_conditions", []))

    joint = cr.get("joint")
    if len(case["citations"]) > 1:
        predicted_label = joint.get("label") if isinstance(joint, dict) else None
        explanation = joint.get("explanation") if isinstance(joint, dict) else None
        if isinstance(joint, dict):
            for q in joint.get("quotes", []):
                quote_resolutions.append(
                    {"scope": "joint", "resolution": q.get("resolution"), "quote_len": len(q.get("quote", ""))}
                )
            missing_conditions.extend(joint.get("missing_conditions", []))
    else:
        rid = next(iter(pairs), None)
        sem = pairs[rid].get("semantic") if rid else None
        predicted_label = sem.get("label") if isinstance(sem, dict) else None
        explanation = sem.get("explanation") if isinstance(sem, dict) else None

    meta = cr.get("execution", {})
    usage = meta.get("usage") or {}
    errors = list(report.get("errors", []))
    if meta.get("reason_code") and not any(e.get("code") == meta["reason_code"] for e in errors):
        errors.append({"code": meta["reason_code"], "stage": "semantic_meta"})

    return {
        "case_id": case["case_id"],
        "gold_label": case["gold_label"],
        "error_subtype": case["error_subtype"],
        "statement_type": case["statement_type"],
        "predicted_label": predicted_label,
        "pair_labels": pair_labels,
        "correct": predicted_label == case["gold_label"],
        "run_status": report.get("run_status"),
        "overall_status": report.get("overall_status"),
        "verification_status": cr.get("verification_status"),
        "content_supported": cr.get("content_supported"),
        "quote_resolutions": quote_resolutions,
        "missing_conditions": list(dict.fromkeys(missing_conditions)),
        "explanation": explanation,
        "slot_analysis": meta.get("slot_analysis"),
        "errors": errors,
        "attempt_count": meta.get("attempt_count", 0),
        "transient_retries": transient_retries,
        "requested_model": meta.get("requested_model"),
        "returned_model": meta.get("returned_model"),
        "latency_ms": round(elapsed_ms, 1),
        "prompt_tokens": usage.get("promptTokenCount") or usage.get("prompt_tokens"),
        "completion_tokens": usage.get("candidatesTokenCount") or usage.get("output_tokens") or usage.get("candidates_tokens"),
        "total_tokens": usage.get("totalTokenCount") or usage.get("total_tokens"),
        "estimated_cost_usd": meta.get("estimated_cost_usd"),
        "gold_rationale": case["gold_rationale"],
        "claim_text": case["claim_text"],
    }


def _safe_div(num: float, den: float) -> float:
    return round(num / den, 4) if den > 0 else 0.0


def _prf(tp: int, fp: int, fn: int) -> dict[str, float | int]:
    p = tp / (tp + fp) if (tp + fp) > 0 else 0.0
    r = tp / (tp + fn) if (tp + fn) > 0 else 0.0
    f1 = 2 * p * r / (p + r) if (p + r) > 0 else 0.0
    return {"tp": tp, "fp": fp, "fn": fn, "precision": round(p, 4), "recall": round(r, 4), "f1": round(f1, 4)}


def compute_metrics(records: list[dict]) -> dict:
    total = len(records)
    correct = sum(1 for r in records if r["predicted_label"] == r["gold_label"])
    accuracy = _safe_div(correct, total)

    # 5-class per-class P/R/F1 & Confusion Matrix (+ ERROR/NONE column)
    pred_cols = [*LABELS, "ERROR/NONE"]
    cm: dict[str, dict[str, int]] = {g: {p: 0 for p in pred_cols} for g in LABELS}
    for r in records:
        g = r["gold_label"]
        p = r["predicted_label"] if r["predicted_label"] in LABELS else "ERROR/NONE"
        cm[g][p] += 1

    per_class: dict[str, dict] = {}
    macro_f1_sum = 0.0
    weighted_f1_sum = 0.0
    for lbl in LABELS:
        tp = cm[lbl][lbl]
        fp = sum(cm[g][lbl] for g in LABELS if g != lbl)
        fn = sum(cm[lbl][p] for p in pred_cols if p != lbl)
        support = sum(cm[lbl].values())
        stats = _prf(tp, fp, fn)
        stats["support"] = support
        per_class[lbl] = stats
        macro_f1_sum += stats["f1"]
        weighted_f1_sum += stats["f1"] * support

    macro_f1 = round(macro_f1_sum / len(LABELS), 4)
    weighted_f1 = round(weighted_f1_sum / total, 4) if total else 0.0

    # Binary Defect Detection — Version A: exclude INSUFFICIENT_CONTEXT
    bin_a_records = [r for r in records if r["gold_label"] != "INSUFFICIENT_CONTEXT"]
    tp_a = sum(1 for r in bin_a_records if r["gold_label"] in DEFECTIVE_LABELS and r["predicted_label"] in DEFECTIVE_LABELS)
    fp_a = sum(1 for r in bin_a_records if r["gold_label"] == "SUPPORTED" and r["predicted_label"] in DEFECTIVE_LABELS)
    fn_a = sum(1 for r in bin_a_records if r["gold_label"] in DEFECTIVE_LABELS and r["predicted_label"] not in DEFECTIVE_LABELS)
    def_total_a = sum(1 for r in bin_a_records if r["gold_label"] in DEFECTIVE_LABELS)
    sup_total_a = sum(1 for r in bin_a_records if r["gold_label"] == "SUPPORTED")
    far_a = _safe_div(
        sum(1 for r in bin_a_records if r["gold_label"] in DEFECTIVE_LABELS and r["predicted_label"] == "SUPPORTED"),
        def_total_a,
    )
    frr_a = _safe_div(
        sum(1 for r in bin_a_records if r["gold_label"] == "SUPPORTED" and r["predicted_label"] != "SUPPORTED"),
        sup_total_a,
    )
    binary_strict = {**_prf(tp_a, fp_a, fn_a), "far": far_a, "frr": frr_a, "n_defective": def_total_a, "n_supported": sup_total_a}

    # Binary Defect Detection — Version B: all 50 cases (NON_SUPPORTED vs SUPPORTED)
    tp_b = sum(1 for r in records if r["gold_label"] in NON_SUPPORTED_LABELS and r["predicted_label"] in NON_SUPPORTED_LABELS)
    fp_b = sum(1 for r in records if r["gold_label"] == "SUPPORTED" and r["predicted_label"] in NON_SUPPORTED_LABELS)
    fn_b = sum(1 for r in records if r["gold_label"] in NON_SUPPORTED_LABELS and r["predicted_label"] not in NON_SUPPORTED_LABELS)
    non_sup_total = sum(1 for r in records if r["gold_label"] in NON_SUPPORTED_LABELS)
    far_b = _safe_div(
        sum(1 for r in records if r["gold_label"] in NON_SUPPORTED_LABELS and r["predicted_label"] == "SUPPORTED"),
        non_sup_total,
    )
    frr_b = _safe_div(
        sum(1 for r in records if r["gold_label"] == "SUPPORTED" and r["predicted_label"] != "SUPPORTED"),
        sup_total_a,
    )
    binary_all = {**_prf(tp_b, fp_b, fn_b), "far": far_b, "frr": frr_b, "n_non_supported": non_sup_total, "n_supported": sup_total_a}

    # Subtype breakdown
    subtypes: dict[str, dict] = {}
    for r in records:
        st = r["error_subtype"]
        entry = subtypes.setdefault(st, {"gold_label": r["gold_label"], "total": 0, "correct": 0, "errors": 0})
        entry["total"] += 1
        if r["predicted_label"] == r["gold_label"]:
            entry["correct"] += 1
        if r["predicted_label"] is None:
            entry["errors"] += 1
    for st, entry in subtypes.items():
        entry["accuracy"] = _safe_div(entry["correct"], entry["total"])

    # Reliability & Cost
    exec_ok = sum(1 for r in records if r["predicted_label"] is not None and not r["errors"])
    quote_fail = sum(
        1 for r in records if any(str(e.get("code", "")).startswith("VERIFY_QUOTE_") for e in r["errors"])
    )
    latencies = sorted(r["latency_ms"] for r in records if r["latency_ms"] is not None)
    mean_lat = round(sum(latencies) / len(latencies), 1) if latencies else 0.0
    p95_idx = min(len(latencies) - 1, math.ceil(0.95 * len(latencies)) - 1) if latencies else 0
    p95_lat = latencies[p95_idx] if latencies else 0.0

    p_toks = [r["prompt_tokens"] for r in records if isinstance(r["prompt_tokens"], int)]
    c_toks = [r["completion_tokens"] for r in records if isinstance(r["completion_tokens"], int)]
    t_toks = [r["total_tokens"] for r in records if isinstance(r["total_tokens"], int)]

    overall_status_dist = dict(Counter(r["overall_status"] for r in records))
    error_code_dist = dict(Counter(e.get("code", "UNKNOWN") for r in records for e in r["errors"]))
    total_transient_retries = sum(int(r.get("transient_retries", 0) or 0) for r in records)

    return {
        "total_cases": total,
        "five_class": {
            "accuracy": accuracy,
            "correct": correct,
            "macro_f1": macro_f1,
            "weighted_f1": weighted_f1,
            "per_class": per_class,
            "confusion_matrix": cm,
        },
        "binary_defect_strict_excl_insufficient": binary_strict,
        "binary_defect_all_non_supported": binary_all,
        "subtype_breakdown": subtypes,
        "reliability_and_cost": {
            "execution_success_count": exec_ok,
            "execution_success_rate": _safe_div(exec_ok, total),
            "quote_failure_count": quote_fail,
            "quote_failure_rate": _safe_div(quote_fail, total),
            "mean_latency_ms": mean_lat,
            "p95_latency_ms": p95_lat,
            "total_prompt_tokens": sum(p_toks),
            "total_completion_tokens": sum(c_toks),
            "total_tokens": sum(t_toks),
            "avg_tokens_per_case": round(sum(t_toks) / len(t_toks), 1) if t_toks else 0.0,
            "total_transient_retries": total_transient_retries,
            "overall_status_distribution": overall_status_dist,
            "error_code_distribution": error_code_dist,
        },
    }


def render_markdown_report(run_meta: dict, metrics: dict, records: list[dict]) -> str:
    fc = metrics["five_class"]
    bs = metrics["binary_defect_strict_excl_insufficient"]
    ba = metrics["binary_defect_all_non_supported"]
    rc = metrics["reliability_and_cost"]

    lines = [
        f"# Báo cáo Đánh giá Verify Agent — {run_meta['run_name']}",
        "",
        f"- **Dataset:** `{run_meta['dataset_id']}` ({metrics['total_cases']} ca)",
        f"- **Model:** `{run_meta['model']}` | **Prompt:** `{run_meta.get('prompt_version', 'verify-semantic-v1')}` | **`resolve_source`:** `False`",
        f"- **Timestamp (UTC):** `{run_meta['completed_at']}`",
        "",
        "## 1. Kết quả tổng quan (5-Class & Binary Defect Detection)",
        "",
        "| Metric | Giá trị |",
        "| :--- | :---: |",
        f"| **5-Class Macro-F1 (Chính)** | **{fc['macro_f1']:.4f}** |",
        f"| 5-Class Accuracy | {fc['accuracy']:.4f} ({fc['correct']}/{metrics['total_cases']}) |",
        f"| 5-Class Weighted-F1 | {fc['weighted_f1']:.4f} |",
        f"| Binary Defect Precision / Recall / F1 (loại `INSUFFICIENT_CONTEXT`) | {bs['precision']:.4f} / {bs['recall']:.4f} / {bs['f1']:.4f} |",
        f"| **False Accept Rate (FAR — Defective -> SUPPORTED)** | **{bs['far']:.4f}** (All Non-Supported: {ba['far']:.4f}) |",
        f"| **False Reject Rate (FRR — SUPPORTED -> Non-Supported)** | **{bs['frr']:.4f}** |",
        f"| Execution Success Rate (không lỗi VerifyError) | {rc['execution_success_rate']:.4f} ({rc['execution_success_count']}/{metrics['total_cases']}) |",
        f"| `VERIFY_QUOTE_*` Failure Rate | {rc['quote_failure_rate']:.4f} ({rc['quote_failure_count']}/{metrics['total_cases']}) |",
        f"| Latency Mean / P95 (ms) | {rc['mean_latency_ms']} ms / {rc['p95_latency_ms']} ms |",
        f"| Tokens Total / Avg per case | {rc['total_tokens']} / {rc['avg_tokens_per_case']} (prompt={rc['total_prompt_tokens']}, completion={rc['total_completion_tokens']}) |",
        f"| Policy `overall_status` distribution | `{rc['overall_status_distribution']}` |",
        f"| Error codes distribution | `{rc['error_code_distribution']}` |",
        "",
        "### Per-Class Precision / Recall / F1",
        "",
        "| Label | Support | TP | FP | FN | Precision | Recall | F1 |",
        "| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |",
    ]
    for lbl in LABELS:
        s = fc["per_class"][lbl]
        lines.append(
            f"| `{lbl}` | {s['support']} | {s['tp']} | {s['fp']} | {s['fn']} | {s['precision']:.4f} | {s['recall']:.4f} | {s['f1']:.4f} |"
        )

    pred_cols = [*LABELS, "ERROR/NONE"]
    lines.extend(
        [
            "",
            "### Confusion Matrix 5×5 (Hàng = Gold, Cột = Predicted)",
            "",
            "| Gold \\ Predicted | " + " | ".join(f"`{c}`" for c in pred_cols) + " |",
            "| :--- | " + " | ".join(":---:" for _ in pred_cols) + " |",
        ]
    )
    for g in LABELS:
        row_vals = " | ".join(str(fc["confusion_matrix"][g][p]) for p in pred_cols)
        lines.append(f"| `{g}` | {row_vals} |")

    lines.extend(
        [
            "",
            "## 2. Breakdown theo nhóm lỗi pháp lý (`error_subtype`)",
            "",
            "| Subtype | Gold Label | Đúng / Tổng | Accuracy / Recall | Lỗi thực thi |",
            "| :--- | :--- | :---: | :---: | :---: |",
        ]
    )
    for st, entry in metrics["subtype_breakdown"].items():
        lines.append(
            f"| `{st}` | `{entry['gold_label']}` | {entry['correct']}/{entry['total']} | {entry['accuracy']:.4f} | {entry['errors']} |"
        )

    wrong = [r for r in records if not r["correct"] or r["errors"]]
    lines.extend(
        [
            "",
            f"## 3. Danh sách toàn bộ ca sai hoặc có lỗi thực thi ({len(wrong)}/{len(records)} ca)",
            "",
        ]
    )
    if not wrong:
        lines.append("_Không có ca nào dự đoán sai hoặc lỗi thực thi._")
    else:
        lines.extend(
            [
                "| ID | Subtype | Gold | Predicted | Errors | Model Explanation | Gold Rationale |",
                "| :---: | :--- | :--- | :--- | :--- | :--- | :--- |",
            ]
        )
        for r in wrong:
            errs = ", ".join(e.get("code", "") for e in r["errors"]) or "-"
            exp = (r["explanation"] or "-").replace("|", "\\|").replace("\n", " ")
            rat = (r["gold_rationale"] or "-").replace("|", "\\|").replace("\n", " ")
            pred = r["predicted_label"] or "ERROR/NONE"
            lines.append(
                f"| `{r['case_id']}` | `{r['error_subtype']}` | `{r['gold_label']}` | `{pred}` | `{errs}` | {exp} | {rat} |"
            )

    return "\n".join(lines) + "\n"


async def run_eval(args: argparse.Namespace) -> None:
    load_dotenv(ROOT / ".env", override=False)
    api_key = os.environ.get("GOOGLE_API_KEY", "").strip()
    if not api_key:
        raise SystemExit("ERROR: GOOGLE_API_KEY is empty in both .env and process env.")

    dataset = json.loads(Path(args.dataset).read_text(encoding="utf-8"))
    cases = dataset["cases"][: args.limit] if args.limit else dataset["cases"]

    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    report_path = Path(args.report) if args.report else out_path.with_name(out_path.stem + "_report.md")
    ledger_path = out_path.with_name(out_path.stem + "_budget_ledger.json")

    existing: dict[str, dict] = {}
    if args.resume and out_path.is_file():
        prev = json.loads(out_path.read_text(encoding="utf-8"))
        for rec in prev.get("results", []):
            existing[rec["case_id"]] = rec
        print(f"Resuming from {out_path}: {len(existing)} cases already completed.")

    loop = asyncio.get_running_loop()
    records_by_id: dict[str, dict] = dict(existing)

    def build_case_agent(case_id: str, attempt_idx: int = 0) -> VerifyAgent:
        # Mirror production ChatService: per-request GenerationBudget ledger.
        case_ledger = out_path.parent / ".ledgers" / f"{out_path.stem}_{case_id}_r{attempt_idx}.json"
        case_ledger.parent.mkdir(parents=True, exist_ok=True)
        if case_ledger.exists():
            case_ledger.unlink()
        ledger = GenerationBudget(case_ledger, max_attempts=10)
        completion = BudgetedGeminiCompletion(
            SecretStr(api_key),
            ledger,
            stage="verify",
            timeout_seconds=60,
            max_input_tokens=4000,
            max_output_tokens=2048,
            audit_content=False,
        )
        if args.verifier == "v2_evidence_first":
            from experiments.verify_eval.verify_v1_semantic import EvidenceFirstSemanticVerifier

            verifier = EvidenceFirstSemanticVerifier(completion, model=args.model, loop=loop)
        else:
            verifier = GeminiSemanticVerifier(completion, model=args.model, loop=loop)
        return VerifyAgent(
            verifier,
            context_builder=ContextBuilder(reader=None),
            limits=VerifyLimits(draft_timeout_seconds=180),
            mode="live",
            max_concurrency=1,
        )

    prompt_version = "verify-semantic-v2" if args.verifier == "v2_evidence_first" else "verify-semantic-v1"

    def save_checkpoint() -> dict:
        ordered = [records_by_id[c["case_id"]] for c in cases if c["case_id"] in records_by_id]
        metrics = compute_metrics(ordered) if ordered else {}
        payload = {
            "run_meta": {
                "run_name": args.run_name,
                "dataset_id": dataset["dataset_id"],
                "model": args.model,
                "verifier": args.verifier,
                "prompt_version": prompt_version,
                "resolve_source": False,
                "max_transient_retries": args.max_transient_retries,
                "completed_at": datetime.now(UTC).isoformat(),
            },
            "metrics": metrics,
            "results": ordered,
        }
        out_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        return payload

    backoffs = (2.0, 4.0)
    for idx, case in enumerate(cases, start=1):
        cid = case["case_id"]
        if cid in records_by_id:
            print(f"[{idx}/{len(cases)}] {cid} SKIP (resumed)")
            continue
        summary, carrier, _ = build_native_bundle(case)
        transient_retries = 0
        rec = None
        for retry_idx in range(args.max_transient_retries + 1):
            agent = build_case_agent(cid, retry_idx)
            started = perf_counter()
            report = await asyncio.to_thread(agent.verify, summary, carrier)
            elapsed_ms = (perf_counter() - started) * 1000.0
            rec = extract_case_record(case, report, elapsed_ms, transient_retries=transient_retries)
            err_codes = {e.get("code") for e in rec["errors"]}
            if (
                rec["predicted_label"] is None
                and err_codes
                and err_codes <= TRANSIENT_CODES
                and retry_idx < args.max_transient_retries
            ):
                transient_retries += 1
                wait_s = backoffs[min(retry_idx, len(backoffs) - 1)]
                print(
                    f"  [retry {transient_retries}/{args.max_transient_retries}] {cid} transient={sorted(err_codes)} sleeping {wait_s}s...",
                    flush=True,
                )
                await asyncio.sleep(wait_s)
                continue
            break
        assert rec is not None
        records_by_id[cid] = rec
        save_checkpoint()
        status_tag = "OK" if rec["correct"] else "WRONG"
        err_str = ",".join(e.get("code", "") for e in rec["errors"]) or "-"
        print(
            f"[{idx}/{len(cases)}] {cid} ({case['error_subtype']}) "
            f"gold={rec['gold_label']} pred={rec['predicted_label']} [{status_tag}] "
            f"lat={rec['latency_ms']}ms retries={transient_retries} errs={err_str}",
            flush=True,
        )
        if idx < len(cases) and args.delay > 0:
            await asyncio.sleep(args.delay)

    final_payload = save_checkpoint()
    md = render_markdown_report(final_payload["run_meta"], final_payload["metrics"], final_payload["results"])
    report_path.write_text(md, encoding="utf-8")
    fc = final_payload["metrics"]["five_class"]
    bs = final_payload["metrics"]["binary_defect_strict_excl_insufficient"]
    print(
        f"\nDONE: {len(final_payload['results'])} cases | Macro-F1={fc['macro_f1']:.4f} | "
        f"Acc={fc['accuracy']:.4f} | FAR={bs['far']:.4f} | FRR={bs['frr']:.4f}"
    )
    print(f"Saved JSON -> {out_path}")
    print(f"Saved Report -> {report_path}")


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--dataset", default=str(Path(__file__).resolve().parent / "vi_legal_verify_50_v1_1.json"))
    p.add_argument("--model", default="gemini-3.5-flash-lite")
    p.add_argument("--verifier", choices=["v1_baseline", "v2_evidence_first"], default="v1_baseline")
    p.add_argument("--run-name", default="Baseline B0 (gemini-3.5-flash-lite, verify-semantic-v1)")
    p.add_argument("--out", default=str(Path(__file__).resolve().parent / "results" / "b0_v1_1_flash_lite.json"))
    p.add_argument("--report", default=None)
    p.add_argument("--limit", type=int, default=None)
    p.add_argument("--resume", action="store_true")
    p.add_argument("--delay", type=float, default=0.8)
    p.add_argument("--max-transient-retries", type=int, default=2)
    return p.parse_args()


if __name__ == "__main__":
    asyncio.run(run_eval(parse_args()))
