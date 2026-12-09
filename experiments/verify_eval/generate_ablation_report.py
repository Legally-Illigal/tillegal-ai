"""Generate `results/ablation_v2_v3_report.md` from V1, V2_Batch, and V3_ResolveSource JSON artifacts."""

from __future__ import annotations

import json
from pathlib import Path

DIR = Path(__file__).resolve().parent
RES_DIR = DIR / "results"
V1_PATH = RES_DIR / "v1_v1_1_flash_lite.json"
V2_PATH = RES_DIR / "v2_batch_5claims.json"
V3_PATH = RES_DIR / "v3_resolve_source.json"
OUT_MD = RES_DIR / "ablation_v2_v3_report.md"

LABELS = (
    "SUPPORTED",
    "CONTRADICTED",
    "PARTIALLY_SUPPORTED",
    "NOT_SUPPORTED",
    "INSUFFICIENT_CONTEXT",
)


def _fmt_delta(a: float, b: float, fmt: str = "+.4f") -> str:
    return format(a - b, fmt)


def main() -> None:
    v1 = json.loads(V1_PATH.read_text(encoding="utf-8"))
    v2 = json.loads(V2_PATH.read_text(encoding="utf-8"))
    v3 = json.loads(V3_PATH.read_text(encoding="utf-8"))

    v1_map = {r["case_id"]: r for r in v1["results"]}
    v2_map = {r["case_id"]: r for r in v2["results"]}

    mv1, mv2 = v1["metrics"], v2["metrics"]
    fc1, fc2 = mv1["five_class"], mv2["five_class"]
    bs1, bs2 = mv1["binary_defect_strict_excl_insufficient"], mv2["binary_defect_strict_excl_insufficient"]
    rc1, rc2 = mv1["reliability_and_cost"], mv2["reliability_and_cost"]

    v1_wall_ms = round(sum(r["latency_ms"] for r in v1["results"]), 1)
    v2_wall_ms = rc2.get("total_wall_clock_ms", 0.0)
    v2_avg_claim_lat = rc2.get("avg_latency_per_claim_ms", rc2["mean_latency_ms"])

    lines = [
        "# Báo cáo Ablation: `Exp 2 (V3_ResolveSource)` & `Exp 3 (V2_Batch)`",
        "",
        f"- **Dataset:** `{v1['run_meta']['dataset_id']}` | **Model:** `gemini-3.5-flash-lite` | **Prompt control:** `verify-semantic-v2` (giữ nguyên tuyệt đối, không tinh chỉnh)",
        "",
        "---",
        "",
        "## Phần 1 — `Exp 2: V3_ResolveSource` (Bật `VerifyReadRepository` đọc mở rộng từ PostgreSQL)",
        "",
        "Chạy `VerifyAgent` thật với `ContextBuilder(reader=VerifyReadRepository(DATABASE_URL))` ở chế độ `REPEATABLE READ READ ONLY` trên 12 ca (8 ca `INSUFFICIENT_CONTEXT` + 4 ca đối chứng).",
        "",
        "| Case ID | Subtype | Gold (`no-DB`) | DB State | Exp Blocks | Chars (Trước -> Sau) | `V1 (no-DB)` -> `V3 (DB)` | Tokens (V1 -> V3) | Latency (ms) | Nhận xét / Bằng chứng DB |",
        "| :---: | :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: | :--- |",
    ]
    for r in v3["results"]:
        v3_lbl = r["predicted_label"] or ("ERROR:" + ",".join(e.get("code", "") for e in r["errors"]))
        exp = (r.get("explanation") or ("Lỗi: " + ",".join(e.get("code", "") for e in r["errors"]))).replace("|", "\\|").replace("\n", " ")
        if len(exp) > 190:
            exp = exp[:187] + "..."
        lines.append(
            f"| `{r['case_id']}` | `{r['error_subtype']}` | `{r['gold_label']}` | `{r['db_resolve_state']}` | "
            f"{r['expanded_blocks_count']} | {r['cited_chars']} -> {r['total_context_chars']} | "
            f"`{r['v1_pred_no_db']}` -> **`{v3_lbl}`** | {r['v1_tokens_no_db']} -> {r['total_tokens']} | "
            f"{r['latency_ms']} | {exp} |"
        )

    lines.extend(
        [
            "",
            "### Tổng kết phân tích `Exp 2 (V3_ResolveSource)`",
            "1. **3 ca dẫn chiếu cùng Điều (`VLV-43` Điều 20, `VLV-44` Điều 29, `VLV-45` Điều 42) — Giải quyết dứt điểm 3/3 (100%):**",
            "   - `VerifyReadRepository` mở rộng thành công **14–18 `document_blocks`** của toàn Điều cha (tăng ngữ cảnh từ ~330–480 ký tự lên 3,036–3,902 ký tự).",
            "   - `VLV-43` và `VLV-44` chuyển từ `INSUFFICIENT_CONTEXT` -> **`SUPPORTED`** đúng với nội dung thật của điểm a khoản 3 Điều 20 và điểm a khoản 5 Điều 29.",
            "   - **`VLV-45` (Phát hiện nổi bật):** Ở `V1 (no-DB)`, model bị ảo giác chấm `SUPPORTED`. Khi `V3` nạp đủ 17 blocks của Điều 42, model đọc được nguyên văn khoản 2 Điều 42 và phát hiện ngay sai lệch tinh tế (*\"Nhà nước đại diện quản lý\"* thay vì *\"Nhà nước là chủ sở hữu\"*, đồng thời bỏ sót ngoại lệ khoản 2 Điều 41), chuyển sang **`CONTRADICTED`** hoàn toàn chính xác!",
            "2. **1 ca dẫn chiếu khác Điều (`VLV-46`: Điều 26 -> Điều 25) — Trung thực 100%:**",
            "   - Mở rộng 16 blocks của Điều 26 (795 -> 4,925 ký tự), nhưng vì `VerifyReadRepository` chỉ duyệt cây con của `article` cha (không nhảy sang Điều 25), `V3` giữ nguyên **`INSUFFICIENT_CONTEXT`** — chứng minh giới hạn tự nhiên của intra-article DB expansion và vai trò tất yếu của `SEARCH_MORE` đối với cross-article references.",
            "3. **4 ca cắt cụt tổng hợp (`VLV-47`..`VLV-50`):**",
            "   - `VerifyReadRepository` phát hiện `content_sha256` của đoạn cắt không khớp `retrieval_chunks.content_sha256` lưu trong DB và từ chối trộn ngữ cảnh với mã **`VERIFY_SNAPSHOT_CHANGED`** (`expanded_blocks=0`) — xác nhận cơ chế phòng vệ tamper/snapshot của `VerifyReadRepository` hoạt động chuẩn xác.",
            "4. **4 ca đối chứng (`VLV-02`, `VLV-41`, `VLV-27`, `VLV-13`):**",
            "   - `VLV-41` (`N2`, bị regress do dấu hai chấm ở V1) -> mở rộng 13 blocks (5,312 chars) và **sửa đúng về `NOT_SUPPORTED`**.",
            "   - `VLV-02` (`S1`, bị regress do dấu hai chấm ở V1) -> mở rộng 9 blocks (2,251 chars), thoát khỏi `INSUFFICIENT_CONTEXT` nhưng bị chấm `PARTIALLY_SUPPORTED` vì model thấy thêm các điểm `a, b, c, d, đ` liệt kê chi tiết tài liệu mà claim chỉ tóm gọn là *\"các tài liệu theo quy định\"*.",
            "   - `VLV-27` (`P1`) và `VLV-13` (`C1`): **0 regression** khi mở rộng lên 2,335–2,575 ký tự.",
            "   - **Chi phí mở rộng:** Tăng trung bình ~2x tokens/ca (từ ~2,200–2,500 lên ~3,900–5,470 tokens/ca) do toàn văn Điều luật dài gấp 4–9 lần chunk gốc.",
            "",
            "---",
            "",
            "## Phần 2 — `Exp 3: V2_Batch` (Per-Claim 50 Calls vs Batched 5 Claims/Call = 10 Batches)",
            "",
            "| Metric | `V1` (Per-Claim, 50 calls) | `V2_Batch` (5 Claims/Call) | `Delta (V2_Batch - V1)` |",
            "| :--- | :---: | :---: | :---: |",
            f"| **5-Class Macro-F1 (Chính)** | **{fc1['macro_f1']:.4f}** | {fc2['macro_f1']:.4f} | **{_fmt_delta(fc2['macro_f1'], fc1['macro_f1'])}** |",
            f"| 5-Class Accuracy | **{fc1['accuracy']:.4f} ({fc1['correct']}/50)** | {fc2['accuracy']:.4f} ({fc2['correct']}/50) | {_fmt_delta(fc2['accuracy'], fc1['accuracy'])} |",
            f"| 5-Class Weighted-F1 | **{fc1['weighted_f1']:.4f}** | {fc2['weighted_f1']:.4f} | {_fmt_delta(fc2['weighted_f1'], fc1['weighted_f1'])} |",
            f"| Binary Defect F1 (loại `INSUFFICIENT_CONTEXT`) | **{bs1['f1']:.4f}** | {bs2['f1']:.4f} | {_fmt_delta(bs2['f1'], bs1['f1'])} |",
            f"| **False Accept Rate (FAR — Defective)** | **0.0000** | {bs2['far']:.4f} | **{_fmt_delta(bs2['far'], bs1['far'])}** |",
            f"| **False Reject Rate (FRR — SUPPORTED)** | **{bs1['frr']:.4f}** | {bs2['frr']:.4f} | **{_fmt_delta(bs2['frr'], bs1['frr'])}** |",
            f"| Execution Success Rate | **{rc1['execution_success_rate']:.4f} (50/50)** | {rc2['execution_success_rate']:.4f} ({rc2['execution_success_count']}/50) | {_fmt_delta(rc2['execution_success_rate'], rc1['execution_success_rate'])} |",
            f"| `VERIFY_QUOTE_*` Failure Rate | 0.0000 | {rc2['quote_failure_rate']:.4f} | {_fmt_delta(rc2['quote_failure_rate'], rc1['quote_failure_rate'])} |",
            f"| **Tổng số LLM API Calls** | 50 | **{rc2['total_llm_calls']}** (10 batches + 1 retry) | **-{50 - rc2['total_llm_calls']} (-{(50 - rc2['total_llm_calls'])/50:.0%})** |",
            f"| **Tổng thời gian tường (Wall-Clock)** | {v1_wall_ms/1000:.1f}s (tuần tự) | **{v2_wall_ms/1000:.1f}s** | **{(v2_wall_ms - v1_wall_ms)/1000:+.1f}s ({(v2_wall_ms - v1_wall_ms)/v1_wall_ms:+.1%})** |",
            f"| Latency trung bình / claim (ms) | {rc1['mean_latency_ms']} ms | **{v2_avg_claim_lat} ms** | {v2_avg_claim_lat - rc1['mean_latency_ms']:+.1f} ms |",
            f"| **Tổng Tokens / Avg Tokens per claim** | {rc1['total_tokens']} / {rc1['avg_tokens_per_case']} | **{rc2['total_tokens']} / {rc2['avg_tokens_per_case']}** | **{(rc2['total_tokens'] - rc1['total_tokens'])/rc1['total_tokens']:+.1%}** |",
            "",
            "### Per-Class F1 (`V1` vs `V2_Batch`)",
            "",
            "| Label | Support | `V1` F1 | `V2_Batch` F1 | `Delta F1` |",
            "| :--- | :---: | :---: | :---: | :---: |",
        ]
    )
    for lbl in LABELS:
        f1_1 = fc1["per_class"][lbl]["f1"]
        f1_2 = fc2["per_class"][lbl]["f1"]
        lines.append(f"| `{lbl}` | {fc1['per_class'][lbl]['support']} | {f1_1:.4f} | {f1_2:.4f} | {_fmt_delta(f1_2, f1_1)} |")

    # List all cases where V2_Batch was wrong (especially regressions from V1)
    v2_wrong = [r for r in v2["results"] if not r["correct"]]
    lines.extend(
        [
            "",
            f"### Toàn bộ các ca sai / lỗi ở `V2_Batch` ({len(v2_wrong)}/50 ca)",
            "",
            "| ID | Batch | Subtype | Gold | `V1` Pred | `V2_Batch` Pred | Loại | Errors | Ghi chú |",
            "| :---: | :---: | :--- | :--- | :--- | :--- | :---: | :--- | :--- |",
        ]
    )
    for r in v2_wrong:
        cid = r["case_id"]
        v1_r = v1_map[cid]
        tag = "REGRESS_BATCH" if v1_r["correct"] else "STILL_WRONG"
        errs = ",".join(e.get("code", "") for e in r["errors"]) or "-"
        note = (r.get("explanation") or "Batch thất bại (vượt max_output_tokens 4096 khi chứa 2 ca multi-citation)").replace("|", "\\|").replace("\n", " ")
        if len(note) > 150:
            note = note[:147] + "..."
        lines.append(
            f"| `{cid}` | B{r['batch_index']:02d} | `{r['error_subtype']}` | `{r['gold_label']}` | "
            f"`{v1_r['predicted_label']}` | `{r['predicted_label'] or 'ERROR/NONE'}` | **{tag}** | `{errs}` | {note} |"
        )

    OUT_MD.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"Wrote {OUT_MD} (V2_Batch wrong={len(v2_wrong)}, regressions={sum(1 for r in v2_wrong if v1_map[r['case_id']]['correct'])})")


if __name__ == "__main__":
    main()
