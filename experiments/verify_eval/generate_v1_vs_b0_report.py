"""Generate recovery comparison JSON and comprehensive B_Lexical vs B0 vs V1 Markdown report."""

from __future__ import annotations

import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from experiments.verify_eval.analyze_b0_recovery import ACTIONS, LABELS, reconstruct_report
from src.applications.tillegal.agents.verify.recovery_policy import propose_recovery

DIR = Path(__file__).resolve().parent
RES_DIR = DIR / "results"
LEX_PATH = RES_DIR / "b_lexical_v1_1.json"
B0_PATH = RES_DIR / "b0_v1_1_flash_lite.json"
V1_PATH = RES_DIR / "v1_v1_1_flash_lite.json"
REC_OUT_PATH = RES_DIR / "recovery_comparison_b0_vs_v1.json"
REPORT_OUT_PATH = RES_DIR / "v1_vs_b0_report.md"


def analyze_recovery(results: list[dict]) -> dict:
    matrix: dict[str, dict[str, int]] = {lbl: {a: 0 for a in ACTIONS} for lbl in LABELS}
    reasons: dict[str, Counter] = defaultdict(Counter)
    per_case: dict[str, dict] = {}
    for rec in results:
        action = propose_recovery(reconstruct_report(rec))
        gl = rec["gold_label"]
        matrix[gl][action.action] += 1
        reasons[gl][f"{action.action}:{action.reason}"] += 1
        per_case[rec["case_id"]] = {
            "gold_label": gl,
            "error_subtype": rec["error_subtype"],
            "predicted_label": rec["predicted_label"],
            "action": action.action,
            "reason": action.reason,
            "missing_conditions_count": len(rec.get("missing_conditions") or []),
        }

    insuff_total = sum(matrix["INSUFFICIENT_CONTEXT"].values())
    insuff_search = matrix["INSUFFICIENT_CONTEXT"]["SEARCH_MORE"]
    part_total = sum(matrix["PARTIALLY_SUPPORTED"].values())
    part_search = matrix["PARTIALLY_SUPPORTED"]["SEARCH_MORE"]
    def_total = sum(sum(matrix[g].values()) for g in ("CONTRADICTED", "PARTIALLY_SUPPORTED", "NOT_SUPPORTED"))
    def_stop = sum(matrix[g]["STOP"] for g in ("CONTRADICTED", "PARTIALLY_SUPPORTED", "NOT_SUPPORTED"))

    return {
        "matrix_gold_x_action": matrix,
        "reasons_by_gold_label": {k: dict(v) for k, v in reasons.items()},
        "summary": {
            "insufficient_search_more_count": insuff_search,
            "insufficient_total": insuff_total,
            "insufficient_search_more_rate": round(insuff_search / insuff_total, 4) if insuff_total else 0.0,
            "partial_search_more_count": part_search,
            "partial_total": part_total,
            "partial_search_more_rate": round(part_search / part_total, 4) if part_total else 0.0,
            "defective_stop_leakage_count": def_stop,
            "defective_total": def_total,
            "defective_stop_leakage_rate": round(def_stop / def_total, 4) if def_total else 0.0,
        },
        "per_case": per_case,
    }


def _fmt_delta(v1_val: float, b0_val: float, *, fmt: str = "+.4f") -> str:
    return format(v1_val - b0_val, fmt)


def _fmt_cm(cm: dict[str, dict[str, int]]) -> list[str]:
    pred_cols = [*LABELS, "ERROR/NONE"]
    out = [
        "| Gold \\ Predicted | " + " | ".join(f"`{c}`" for c in pred_cols) + " |",
        "| :--- | " + " | ".join(":---:" for _ in pred_cols) + " |",
    ]
    for g in LABELS:
        vals = " | ".join(str(cm[g][p]) for p in pred_cols)
        out.append(f"| `{g}` | {vals} |")
    return out


def _compact_slots(slots: dict | None) -> str:
    if not slots:
        return "-"
    target = slots.get("joint") or next(iter(slots.values()), None)
    if not isinstance(target, dict):
        return "-"
    return (
        f"subj={target.get('subject_authority')}, num={target.get('numeric_temporal')}, "
        f"neg={target.get('negation_modality')}, cond={target.get('conditions_exceptions')}, "
        f"clos={target.get('context_closure')}"
    )


def main() -> None:
    lex = json.loads(LEX_PATH.read_text(encoding="utf-8"))
    b0 = json.loads(B0_PATH.read_text(encoding="utf-8"))
    v1 = json.loads(V1_PATH.read_text(encoding="utf-8"))

    rec_b0 = analyze_recovery(b0["results"])
    rec_v1 = analyze_recovery(v1["results"])
    rec_payload = {
        "dataset_id": v1["run_meta"]["dataset_id"],
        "b0": rec_b0,
        "v1": rec_v1,
    }
    REC_OUT_PATH.write_text(json.dumps(rec_payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    ml, mb, mv = lex["metrics"], b0["metrics"], v1["metrics"]
    fcl, fcb, fcv = ml["five_class"], mb["five_class"], mv["five_class"]
    bsl, bsb, bsv = (
        ml["binary_defect_strict_excl_insufficient"],
        mb["binary_defect_strict_excl_insufficient"],
        mv["binary_defect_strict_excl_insufficient"],
    )
    bal, bab, bav = (
        ml["binary_defect_all_non_supported"],
        mb["binary_defect_all_non_supported"],
        mv["binary_defect_all_non_supported"],
    )
    rcl, rcb, rcv = ml["reliability_and_cost"], mb["reliability_and_cost"], mv["reliability_and_cost"]

    lines = [
        "# Báo cáo Đối chứng Thực nghiệm: `B_Lexical` vs `B0 (verify-semantic-v1)` vs `V1 (verify-semantic-v2)`",
        "",
        f"- **Dataset:** `{v1['run_meta']['dataset_id']}` (50 ca chuẩn hóa đóng băng `v1.1.0`)",
        f"- **Model (B0 & V1):** `{v1['run_meta']['model']}` | **`resolve_source`:** `False` | **Quote Guard:** `resolve_quote()` nguyên văn của codebase",
        "",
        "## 1. Bảng so sánh tổng hợp (Overall Metrics)",
        "",
        "| Metric | `B_Lexical` (Phi-LLM) | `B0` (`verify-semantic-v1`) | `V1` (`verify-semantic-v2`) | `Delta (V1 - B0)` |",
        "| :--- | :---: | :---: | :---: | :---: |",
        f"| **5-Class Macro-F1 (Chỉ số chính)** | {fcl['macro_f1']:.4f} | {fcb['macro_f1']:.4f} | **{fcv['macro_f1']:.4f}** | **{_fmt_delta(fcv['macro_f1'], fcb['macro_f1'])}** |",
        f"| 5-Class Accuracy | {fcl['accuracy']:.4f} ({fcl['correct']}/50) | {fcb['accuracy']:.4f} ({fcb['correct']}/50) | **{fcv['accuracy']:.4f} ({fcv['correct']}/50)** | **{_fmt_delta(fcv['accuracy'], fcb['accuracy'])}** |",
        f"| 5-Class Weighted-F1 | {fcl['weighted_f1']:.4f} | {fcb['weighted_f1']:.4f} | **{fcv['weighted_f1']:.4f}** | **{_fmt_delta(fcv['weighted_f1'], fcb['weighted_f1'])}** |",
        f"| Binary Defect F1 (loại `INSUFFICIENT_CONTEXT`) | {bsl['f1']:.4f} | {bsb['f1']:.4f} | **{bsv['f1']:.4f}** | {_fmt_delta(bsv['f1'], bsb['f1'])} |",
        f"| Binary Defect Precision / Recall (loại `INSUFFICIENT_CONTEXT`) | {bsl['precision']:.4f} / {bsl['recall']:.4f} | {bsb['precision']:.4f} / {bsb['recall']:.4f} | {bsv['precision']:.4f} / {bsv['recall']:.4f} | {_fmt_delta(bsv['precision'], bsb['precision'])} / {_fmt_delta(bsv['recall'], bsb['recall'])} |",
        f"| Binary Defect F1 (All Non-Supported vs Supported) | {bal['f1']:.4f} | {bab['f1']:.4f} | **{bav['f1']:.4f}** | {_fmt_delta(bav['f1'], bab['f1'])} |",
        f"| **False Accept Rate (FAR — Defective -> SUPPORTED)** | {bsl['far']:.4f} | {bsb['far']:.4f} | **{bsv['far']:.4f}** | **{_fmt_delta(bsv['far'], bsb['far'])}** |",
        f"| **False Accept Rate (All Non-Supported -> SUPPORTED)** | {bal['far']:.4f} | {bab['far']:.4f} | **{bav['far']:.4f}** | **{_fmt_delta(bav['far'], bab['far'])}** |",
        f"| **False Reject Rate (FRR — SUPPORTED -> Non-Supported)** | {bsl['frr']:.4f} | {bsb['frr']:.4f} | **{bsv['frr']:.4f}** | {_fmt_delta(bsv['frr'], bsb['frr'])} |",
        f"| Execution Success Rate | {rcl['execution_success_rate']:.4f} | {rcb['execution_success_rate']:.4f} | {rcv['execution_success_rate']:.4f} | {_fmt_delta(rcv['execution_success_rate'], rcb['execution_success_rate'])} |",
        f"| `VERIFY_QUOTE_*` Failure Rate | 0.0000 | {rcb['quote_failure_rate']:.4f} | {rcv['quote_failure_rate']:.4f} | {_fmt_delta(rcv['quote_failure_rate'], rcb['quote_failure_rate'])} |",
        f"| Latency Mean / P95 (ms) | {rcl['mean_latency_ms']} / {rcl['p95_latency_ms']} | {rcb['mean_latency_ms']} / {rcb['p95_latency_ms']} | {rcv['mean_latency_ms']} / {rcv['p95_latency_ms']} | {_fmt_delta(rcv['mean_latency_ms'], rcb['mean_latency_ms'], fmt='+.1f')} ms |",
        f"| Tokens Avg / Total | 0 / 0 | {rcb['avg_tokens_per_case']} / {rcb['total_tokens']} | {rcv['avg_tokens_per_case']} / {rcv['total_tokens']} | {_fmt_delta(rcv['avg_tokens_per_case'], rcb['avg_tokens_per_case'], fmt='+.1f')} /ca |",
        f"| Transient Retries | 0 | {rcb.get('total_transient_retries', 0)} | {rcv.get('total_transient_retries', 0)} | {rcv.get('total_transient_retries', 0) - rcb.get('total_transient_retries', 0):+d} |",
        "",
        "### Per-Class Precision / Recall / F1 (`B0` vs `V1`)",
        "",
        "| Label | Support | B0 P / R / F1 | V1 P / R / F1 | Delta F1 |",
        "| :--- | :---: | :---: | :---: | :---: |",
    ]
    for lbl in LABELS:
        sb = fcb["per_class"][lbl]
        sv = fcv["per_class"][lbl]
        lines.append(
            f"| `{lbl}` | {sb['support']} | {sb['precision']:.4f} / {sb['recall']:.4f} / {sb['f1']:.4f} | "
            f"{sv['precision']:.4f} / {sv['recall']:.4f} / **{sv['f1']:.4f}** | **{_fmt_delta(sv['f1'], sb['f1'])}** |"
        )

    lines.extend(["", "## 2. Confusion Matrix 5×5", "", "### B0 (`verify-semantic-v1` trên `v1.1`)", ""])
    lines.extend(_fmt_cm(fcb["confusion_matrix"]))
    lines.extend(["", "### V1 (`verify-semantic-v2` trên `v1.1`)", ""])
    lines.extend(_fmt_cm(fcv["confusion_matrix"]))

    lines.extend(
        [
            "",
            "## 3. Breakdown theo nhóm lỗi pháp lý (`error_subtype`: B0 vs V1)",
            "",
            "| Subtype | Gold Label | `B_Lexical` | `B0 (v1.1)` | `V1 (v1.1)` | `Delta (V1 - B0)` |",
            "| :--- | :--- | :---: | :---: | :---: | :---: |",
        ]
    )
    for st in mb["subtype_breakdown"]:
        sl = ml["subtype_breakdown"][st]
        sb = mb["subtype_breakdown"][st]
        sv = mv["subtype_breakdown"][st]
        lines.append(
            f"| `{st}` | `{sb['gold_label']}` | {sl['correct']}/{sl['total']} ({sl['accuracy']:.2f}) | "
            f"{sb['correct']}/{sb['total']} ({sb['accuracy']:.2f}) | "
            f"**{sv['correct']}/{sv['total']} ({sv['accuracy']:.2f})** | "
            f"{_fmt_delta(sv['accuracy'], sb['accuracy'], fmt='+.2f')} |"
        )

    lines.extend(
        [
            "",
            "## 4. So sánh tác động lên `propose_recovery()` (`B0` vs `V1`)",
            "",
            "| Chỉ số Recovery | `B0 (v1.1)` | `V1 (v1.1)` | `Delta` |",
            "| :--- | :---: | :---: | :---: |",
            f"| `SEARCH_MORE` trên `INSUFFICIENT_CONTEXT` (mục tiêu cao) | {rec_b0['summary']['insufficient_search_more_count']}/{rec_b0['summary']['insufficient_total']} ({rec_b0['summary']['insufficient_search_more_rate']:.2%}) | **{rec_v1['summary']['insufficient_search_more_count']}/{rec_v1['summary']['insufficient_total']} ({rec_v1['summary']['insufficient_search_more_rate']:.2%})** | **{_fmt_delta(rec_v1['summary']['insufficient_search_more_rate']*100, rec_b0['summary']['insufficient_search_more_rate']*100, fmt='+.1f')}%** |",
            f"| `SEARCH_MORE` trên `PARTIALLY_SUPPORTED` | {rec_b0['summary']['partial_search_more_count']}/{rec_b0['summary']['partial_total']} ({rec_b0['summary']['partial_search_more_rate']:.2%}) | {rec_v1['summary']['partial_search_more_count']}/{rec_v1['summary']['partial_total']} ({rec_v1['summary']['partial_search_more_rate']:.2%}) | {_fmt_delta(rec_v1['summary']['partial_search_more_rate']*100, rec_b0['summary']['partial_search_more_rate']*100, fmt='+.1f')}% |",
            f"| Lọt lỗi `STOP` trên ca `DEFECTIVE` (mục tiêu 0%) | {rec_b0['summary']['defective_stop_leakage_count']}/{rec_b0['summary']['defective_total']} ({rec_b0['summary']['defective_stop_leakage_rate']:.2%}) | **{rec_v1['summary']['defective_stop_leakage_count']}/{rec_v1['summary']['defective_total']} ({rec_v1['summary']['defective_stop_leakage_rate']:.2%})** | **{_fmt_delta(rec_v1['summary']['defective_stop_leakage_rate']*100, rec_b0['summary']['defective_stop_leakage_rate']*100, fmt='+.1f')}%** |",
            "",
            "### Phân bố `gold_label × recovery_action` (`B0` -> `V1`)",
            "",
            "| Gold Label | `SEARCH_MORE` (B0 -> V1) | `REVISE_DRAFT` (B0 -> V1) | `RETRY_VERIFY` (B0 -> V1) | `STOP` (B0 -> V1) |",
            "| :--- | :---: | :---: | :---: | :---: |",
        ]
    )
    for g in LABELS:
        mb_g, mv_g = rec_b0["matrix_gold_x_action"][g], rec_v1["matrix_gold_x_action"][g]
        lines.append(
            f"| `{g}` | {mb_g['SEARCH_MORE']} -> **{mv_g['SEARCH_MORE']}** | "
            f"{mb_g['REVISE_DRAFT']} -> **{mv_g['REVISE_DRAFT']}** | "
            f"{mb_g['RETRY_VERIFY']} -> **{mv_g['RETRY_VERIFY']}** | "
            f"{mb_g['STOP']} -> **{mv_g['STOP']}** |"
        )

    b0_by_id = {r["case_id"]: r for r in b0["results"]}
    v1_by_id = {r["case_id"]: r for r in v1["results"]}

    fixed = [cid for cid in v1_by_id if v1_by_id[cid]["correct"] and not b0_by_id[cid]["correct"]]
    still_wrong_or_regressed = [
        cid for cid in v1_by_id if (not v1_by_id[cid]["correct"]) or (b0_by_id[cid]["correct"] and not v1_by_id[cid]["correct"])
    ]

    lines.extend(
        [
            "",
            f"## 5. Phân tích Case Study chi tiết",
            "",
            f"### 5.1. Các ca `V1` sửa đúng so với `B0` ({len(fixed)} ca)",
            "",
        ]
    )
    if not fixed:
        lines.append("_Không có ca nào sửa đúng thêm._")
    else:
        lines.extend(
            [
                "| ID | Subtype | Gold | B0 -> V1 | V1 `slot_analysis` | V1 `missing_conditions` | V1 Explanation |",
                "| :---: | :--- | :--- | :---: | :--- | :--- | :--- |",
            ]
        )
        for cid in fixed:
            rb, rv = b0_by_id[cid], v1_by_id[cid]
            mc = "; ".join(rv.get("missing_conditions") or []) or "-"
            exp = (rv.get("explanation") or "-").replace("|", "\\|").replace("\n", " ")
            lines.append(
                f"| `{cid}` | `{rv['error_subtype']}` | `{rv['gold_label']}` | `{rb['predicted_label']}` -> **`{rv['predicted_label']}`** | "
                f"`{_compact_slots(rv.get('slot_analysis'))}` | {mc.replace('|', '\\|')} | {exp} |"
            )

    lines.extend(
        [
            "",
            f"### 5.2. Toàn bộ các ca `V1` còn sai hoặc bị regress so với `B0` ({len(still_wrong_or_regressed)} ca)",
            "",
        ]
    )
    if not still_wrong_or_regressed:
        lines.append("_Không có ca nào sai hoặc regress!_")
    else:
        lines.extend(
            [
                "| ID | Subtype | Gold | B0 Pred | V1 Pred | Status | V1 `slot_analysis` | V1 Explanation | Gold Rationale |",
                "| :---: | :--- | :--- | :--- | :--- | :---: | :--- | :--- | :--- |",
            ]
        )
        for cid in still_wrong_or_regressed:
            rb, rv = b0_by_id[cid], v1_by_id[cid]
            tag = "REGRESS" if rb["correct"] and not rv["correct"] else "STILL_WRONG"
            exp = (rv.get("explanation") or "-").replace("|", "\\|").replace("\n", " ")
            rat = (rv.get("gold_rationale") or "-").replace("|", "\\|").replace("\n", " ")
            lines.append(
                f"| `{cid}` | `{rv['error_subtype']}` | `{rv['gold_label']}` | `{rb['predicted_label']}` | `{rv['predicted_label']}` | "
                f"**{tag}** | `{_compact_slots(rv.get('slot_analysis'))}` | {exp} | {rat} |"
            )

    REPORT_OUT_PATH.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"Wrote {REC_OUT_PATH} and {REPORT_OUT_PATH}")
    print(f"Fixed by V1: {len(fixed)} ({fixed})")
    print(f"Wrong/Regressed in V1: {len(still_wrong_or_regressed)} ({still_wrong_or_regressed})")


if __name__ == "__main__":
    main()
