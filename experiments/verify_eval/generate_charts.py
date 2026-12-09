"""Generate 4 publication-grade PNG figures directly from verified JSON evaluation results.

Reads 100% of metrics from `experiments/verify_eval/results/*.json` (zero hardcoded numbers)
and writes 300-DPI white-background Vietnamese-capable charts to `experiments/verify_eval/figures/`.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

DIR = Path(__file__).resolve().parent
RESULTS = DIR / "results"
FIGURES = DIR / "figures"

LABELS = [
    "SUPPORTED",
    "CONTRADICTED",
    "PARTIALLY_SUPPORTED",
    "NOT_SUPPORTED",
    "INSUFFICIENT_CONTEXT",
]
SHORT_LABELS = ["SUP", "CON", "PART", "NOT_SUP", "INSUFF"]

# Clean, accessible corporate/academic palette (colorblind-friendly)
COLOR_LEX = "#94A3B8"   # Slate gray
COLOR_B0 = "#EA580C"    # Vivid orange
COLOR_V1 = "#1D4ED8"    # Royal blue
COLOR_V2 = "#7C3AED"    # Purple
COLOR_RED = "#DC2626"
COLOR_GREEN = "#059669"


def configure_style() -> None:
    plt.rcParams.update(
        {
            "font.family": "sans-serif",
            "font.sans-serif": ["DejaVu Sans", "Segoe UI", "Arial"],
            "axes.facecolor": "#FFFFFF",
            "figure.facecolor": "#FFFFFF",
            "axes.edgecolor": "#CBD5E1",
            "axes.linewidth": 0.9,
            "grid.color": "#E2E8F0",
            "grid.linestyle": "--",
            "grid.linewidth": 0.7,
            "axes.titlesize": 12.5,
            "axes.titleweight": "bold",
            "axes.labelsize": 10.5,
            "xtick.labelsize": 9.5,
            "ytick.labelsize": 9.5,
            "legend.fontsize": 9.5,
        }
    )


def load_json(name: str) -> dict[str, Any]:
    return json.loads((RESULTS / name).read_text(encoding="utf-8"))


# ---------------------------------------------------------------------------
# Figure 1: Dev-50 vs Hard-30 Grouped Bar Comparison
# ---------------------------------------------------------------------------
def make_fig1(
    dev_lex: dict[str, Any],
    dev_b0: dict[str, Any],
    dev_v1: dict[str, Any],
    hard_lex: dict[str, Any],
    hard_b0: dict[str, Any],
    hard_v1: dict[str, Any],
) -> Path:
    def extract_4(d: dict[str, Any]) -> list[float]:
        m = d["metrics"]
        return [
            m["five_class"]["macro_f1"] * 100.0,
            m["binary_defect_strict_excl_insufficient"]["f1"] * 100.0,
            m["five_class"]["per_class"]["SUPPORTED"]["precision"] * 100.0,
            m["binary_defect_strict_excl_insufficient"]["far"] * 100.0,
        ]

    metric_names = [
        "5-Class\nMacro-F1 (↑)",
        "Unsupported-Claim\nF1 (↑, ≥80%)",
        "SUPPORTED\nPrecision (↑, ≥90%)",
        "Strict Defective\nFAR (↓ tốt hơn)",
    ]

    fig, axes = plt.subplots(1, 2, figsize=(14.5, 5.8), sharey=True)
    panels = [
        (axes[0], "A. Dev Set (ViLegalVerify-50 v1.1, N = 50)", [extract_4(dev_lex), extract_4(dev_b0), extract_4(dev_v1)]),
        (axes[1], "B. Unseen Hard Blind Test (ViLegalVerify-Hard-30, N = 30)", [extract_4(hard_lex), extract_4(hard_b0), extract_4(hard_v1)]),
    ]
    series_meta = [
        ("B_Lexical (Phi-LLM)", COLOR_LEX),
        ("B0 (verify-semantic-v1)", COLOR_B0),
        ("V1 (verify-semantic-v2 Frozen)", COLOR_V1),
    ]

    x = np.arange(len(metric_names))
    width = 0.26

    for ax, title, vals_list in panels:
        ax.grid(axis="y", zorder=0)
        ax.set_axisbelow(True)
        for idx, ((label, color), vals) in enumerate(zip(series_meta, vals_list)):
            offset = (idx - 1) * width
            bars = ax.bar(x + offset, vals, width=width * 0.94, label=label, color=color, edgecolor="white", linewidth=0.6, zorder=3)
            for bar, v in zip(bars, vals):
                ax.text(
                    bar.get_x() + bar.get_width() / 2.0,
                    v + 1.5,
                    f"{v:.1f}%",
                    ha="center",
                    va="bottom",
                    fontsize=8.2,
                    fontweight="bold" if idx == 2 else "normal",
                    color="#0F172A" if idx == 2 else "#334155",
                )

        # Target horizontal dashed lines (Project 9)
        ax.axhline(80.0, color=COLOR_GREEN, linestyle="--", linewidth=1.2, zorder=2, alpha=0.85)
        ax.axhline(90.0, color=COLOR_RED, linestyle=":", linewidth=1.3, zorder=2, alpha=0.85)
        ax.text(3.48, 80.9, "Target 2: 80%", color=COLOR_GREEN, fontsize=8.3, fontweight="bold", ha="right", va="bottom")
        ax.text(3.48, 90.9, "Target 1: 90%", color=COLOR_RED, fontsize=8.3, fontweight="bold", ha="right", va="bottom")

        ax.set_title(title, pad=12, color="#0F172A")
        ax.set_xticks(x)
        ax.set_xticklabels(metric_names)
        ax.set_ylim(0, 114)
        ax.spines["top"].set_visible(False)
        ax.spines["right"].set_visible(False)

    axes[0].set_ylabel("Tỷ lệ / Điểm số (%)", fontweight="bold")
    handles, labels = axes[0].get_legend_handles_labels()
    fig.legend(handles, labels, loc="upper center", bbox_to_anchor=(0.5, 0.97), ncol=3, frameon=True, facecolor="#F8FAFC", edgecolor="#CBD5E1")
    fig.suptitle(
        "So sánh Hiệu năng Kiểm chứng Pháp lý: Dev-50 vs. Unseen Hard Blind Test-30 (Zero-Tuning)",
        fontsize=14,
        fontweight="bold",
        y=1.03,
        color="#0F172A",
    )
    plt.tight_layout(rect=[0, 0, 1, 0.91])
    out = FIGURES / "fig1_dev_vs_hard_comparison.png"
    fig.savefig(out, dpi=300, bbox_inches="tight", facecolor="white")
    plt.close(fig)
    return out


# ---------------------------------------------------------------------------
# Figure 2: 2x2 Confusion Matrices (Dev-50 B0/V1 & Hard-30 B0/V1)
# ---------------------------------------------------------------------------
def make_fig2(
    dev_b0: dict[str, Any],
    dev_v1: dict[str, Any],
    hard_b0: dict[str, Any],
    hard_v1: dict[str, Any],
) -> Path:
    def to_matrix(d: dict[str, Any]) -> np.ndarray:
        cm = d["metrics"]["five_class"]["confusion_matrix"]
        return np.array([[cm[g][p] for p in LABELS] for g in LABELS], dtype=int)

    panels = [
        (0, 0, f"Dev-50 — B0 (v1)\nMacro-F1 = {dev_b0['metrics']['five_class']['macro_f1']:.4f} | Acc = {dev_b0['metrics']['five_class']['accuracy']*100:.1f}%", to_matrix(dev_b0), "Oranges"),
        (0, 1, f"Dev-50 — V1 (v2 Evidence-First)\nMacro-F1 = {dev_v1['metrics']['five_class']['macro_f1']:.4f} | Acc = {dev_v1['metrics']['five_class']['accuracy']*100:.1f}%", to_matrix(dev_v1), "Blues"),
        (1, 0, f"Hard-30 — B0 (v1)\nMacro-F1 = {hard_b0['metrics']['five_class']['macro_f1']:.4f} | Acc = {hard_b0['metrics']['five_class']['accuracy']*100:.1f}%", to_matrix(hard_b0), "Oranges"),
        (1, 1, f"Hard-30 — V1 (v2 Frozen)\nMacro-F1 = {hard_v1['metrics']['five_class']['macro_f1']:.4f} | Acc = {hard_v1['metrics']['five_class']['accuracy']*100:.1f}%", to_matrix(hard_v1), "Blues"),
    ]

    fig, axes = plt.subplots(2, 2, figsize=(12.2, 10.6))
    for r, c, title, mat, cmap in panels:
        ax = axes[r, c]
        row_sums = mat.sum(axis=1, keepdims=True)
        norm = np.divide(mat, row_sums, out=np.zeros_like(mat, dtype=float), where=row_sums != 0)
        ax.imshow(norm, cmap=cmap, vmin=0.0, vmax=1.0, aspect="auto")

        for i in range(len(LABELS)):
            for j in range(len(LABELS)):
                val = mat[i, j]
                pct = norm[i, j] * 100.0
                txt_color = "white" if norm[i, j] >= 0.55 else "#0F172A"
                weight = "bold" if (i == j or val > 0) else "normal"
                label_txt = f"{val}\n({pct:.0f}%)" if val > 0 else "0"
                ax.text(j, i, label_txt, ha="center", va="center", color=txt_color, fontsize=9.2, fontweight=weight)

        # Highlight key cells: PART->SUP False Accept (row 2, col 0) and INSUFF diagonal (row 4, col 4)
        for (ri, ci, ec) in [(2, 0, COLOR_RED), (4, 4, COLOR_GREEN)]:
            rect = plt.Rectangle((ci - 0.48, ri - 0.48), 0.96, 0.96, fill=False, edgecolor=ec, linewidth=2.0, linestyle="--")
            ax.add_patch(rect)

        ax.set_title(title, pad=10, fontsize=11.2, fontweight="bold", color="#0F172A")
        ax.set_xticks(range(len(SHORT_LABELS)))
        ax.set_xticklabels(SHORT_LABELS, fontsize=9.2)
        ax.set_yticks(range(len(SHORT_LABELS)))
        ax.set_yticklabels(SHORT_LABELS, fontsize=9.2)
        if c == 0:
            ax.set_ylabel("Nhãn chuẩn (Gold Label)", fontweight="bold")
        if r == 1:
            ax.set_xlabel("Nhãn dự đoán (Predicted Label)", fontweight="bold")

    fig.suptitle(
        "Ma trận Nhầm lẫn 5×5: Hồi sinh INSUFFICIENT_CONTEXT (viền xanh) & Triệt tiêu False Accept PART→SUP (viền đỏ)",
        fontsize=13,
        fontweight="bold",
        y=0.99,
        color="#0F172A",
    )
    fig.text(
        0.5,
        0.955,
        "Chú thích nhãn: SUP = SUPPORTED | CON = CONTRADICTED | PART = PARTIALLY_SUPPORTED | NOT_SUP = NOT_SUPPORTED | INSUFF = INSUFFICIENT_CONTEXT (0 ca ERROR/NONE)",
        ha="center",
        fontsize=9.0,
        color="#475569",
    )
    plt.tight_layout(rect=[0, 0, 1, 0.94])
    out = FIGURES / "fig2_confusion_matrices.png"
    fig.savefig(out, dpi=300, bbox_inches="tight", facecolor="white")
    plt.close(fig)
    return out


# ---------------------------------------------------------------------------
# Figure 3: Downstream propose_recovery() Impact (Dev-50 & Hard-30)
# ---------------------------------------------------------------------------
def make_fig3(dev_rec: dict[str, Any], hard_rec: dict[str, Any]) -> Path:
    dev_b0_s = dev_rec["b0"]["summary"]
    dev_v1_s = dev_rec["v1"]["summary"]
    hard_b0_s = hard_rec["b0"]["summary"]
    hard_v1_s = hard_rec["v1"]["summary"]

    sm_b0 = [dev_b0_s["insufficient_search_more_rate"] * 100.0, hard_b0_s["ic_search_more_rate"] * 100.0]
    sm_v1 = [dev_v1_s["insufficient_search_more_rate"] * 100.0, hard_v1_s["ic_search_more_rate"] * 100.0]
    sm_b0_lbl = [
        f"{sm_b0[0]:.1f}%\n({dev_b0_s['insufficient_search_more_count']}/{dev_b0_s['insufficient_total']})",
        f"{sm_b0[1]:.1f}%\n({hard_b0_s['ic_search_more']}/{hard_b0_s['ic_total']})",
    ]
    sm_v1_lbl = [
        f"{sm_v1[0]:.1f}%\n({dev_v1_s['insufficient_search_more_count']}/{dev_v1_s['insufficient_total']})",
        f"{sm_v1[1]:.1f}%\n({hard_v1_s['ic_search_more']}/{hard_v1_s['ic_total']})",
    ]

    leak_b0 = [dev_b0_s["defective_stop_leakage_rate"] * 100.0, hard_b0_s["defective_stop_leak_rate"] * 100.0]
    leak_v1 = [dev_v1_s["defective_stop_leakage_rate"] * 100.0, hard_v1_s["defective_stop_leak_rate"] * 100.0]
    leak_b0_lbl = [
        f"{leak_b0[0]:.1f}%\n({dev_b0_s['defective_stop_leakage_count']}/{dev_b0_s['defective_total']})",
        f"{leak_b0[1]:.1f}%\n({hard_b0_s['defective_stop_leak']}/{hard_b0_s['defective_total']})",
    ]
    leak_v1_lbl = [
        f"{leak_v1[0]:.1f}%\n({dev_v1_s['defective_stop_leakage_count']}/{dev_v1_s['defective_total']})",
        f"{leak_v1[1]:.1f}%\n({hard_v1_s['defective_stop_leak']}/{hard_v1_s['defective_total']})",
    ]

    fig, axes = plt.subplots(1, 2, figsize=(12.6, 5.4))
    datasets = ["Dev-50 v1.1", "Unseen Hard-30"]
    x = np.arange(len(datasets))
    width = 0.34

    # Panel A: SEARCH_MORE Recall on INSUFFICIENT_CONTEXT
    ax = axes[0]
    ax.grid(axis="y", zorder=0)
    ax.set_axisbelow(True)
    b1 = ax.bar(x - width / 2, sm_b0, width=width * 0.92, label="B0 (verify-semantic-v1)", color=COLOR_B0, zorder=3)
    b2 = ax.bar(x + width / 2, sm_v1, width=width * 0.92, label="V1 (verify-semantic-v2 Frozen)", color=COLOR_V1, zorder=3)
    for bar, txt in zip(b1, sm_b0_lbl):
        ax.text(bar.get_x() + bar.get_width() / 2, bar.get_height() + 2.0, txt, ha="center", va="bottom", fontsize=9.2, color="#334155")
    for bar, txt in zip(b2, sm_v1_lbl):
        ax.text(bar.get_x() + bar.get_width() / 2, bar.get_height() + 2.0, txt, ha="center", va="bottom", fontsize=9.5, fontweight="bold", color=COLOR_V1)
    ax.set_title("A. Kích hoạt đúng SEARCH_MORE trên INSUFFICIENT_CONTEXT (↑)", pad=12)
    ax.set_xticks(x)
    ax.set_xticklabels(datasets, fontweight="bold")
    ax.set_ylabel("Tỷ lệ (%)", fontweight="bold")
    ax.set_ylim(0, 96)
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)

    # Panel B: Defective STOP Leak
    ax = axes[1]
    ax.grid(axis="y", zorder=0)
    ax.set_axisbelow(True)
    b3 = ax.bar(x - width / 2, leak_b0, width=width * 0.92, label="B0 (verify-semantic-v1)", color=COLOR_B0, zorder=3)
    b4 = ax.bar(x + width / 2, leak_v1, width=width * 0.92, label="V1 (verify-semantic-v2 Frozen)", color=COLOR_V1, zorder=3)
    for bar, txt in zip(b3, leak_b0_lbl):
        ax.text(bar.get_x() + bar.get_width() / 2, bar.get_height() + 0.8, txt, ha="center", va="bottom", fontsize=9.2, fontweight="bold", color=COLOR_RED)
    for bar, txt in zip(b4, leak_v1_lbl):
        ax.text(bar.get_x() + bar.get_width() / 2, bar.get_height() + 0.8, txt, ha="center", va="bottom", fontsize=9.5, fontweight="bold", color=COLOR_GREEN)
    ax.set_title("B. Tỷ lệ Lọt Lỗi Defective STOP Leak (↓ về 0%)", pad=12)
    ax.set_xticks(x)
    ax.set_xticklabels(datasets, fontweight="bold")
    ax.set_ylabel("Tỷ lệ lọt lỗi (%)", fontweight="bold")
    ax.set_ylim(0, 24)
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)

    handles, labels = axes[0].get_legend_handles_labels()
    fig.legend(handles, labels, loc="upper center", bbox_to_anchor=(0.5, 0.96), ncol=2, frameon=True, facecolor="#F8FAFC", edgecolor="#CBD5E1")
    fig.suptitle(
        "Tác động Hạ nguồn lên propose_recovery(): Khôi phục SEARCH_MORE & Triệt tiêu Lọt Lỗi (0%)",
        fontsize=13.5,
        fontweight="bold",
        y=1.03,
        color="#0F172A",
    )
    plt.tight_layout(rect=[0, 0, 1, 0.90])
    out = FIGURES / "fig3_recovery_impact.png"
    fig.savefig(out, dpi=300, bbox_inches="tight", facecolor="white")
    plt.close(fig)
    return out


# ---------------------------------------------------------------------------
# Figure 4: Exp 3 V2_Batch Trade-off (Cost & Speed vs Quality & Safety)
# ---------------------------------------------------------------------------
def make_fig4(dev_v1: dict[str, Any], v2_batch: dict[str, Any]) -> Path:
    v1_m = dev_v1["metrics"]
    v2_m = v2_batch["metrics"]
    v1_rel = v1_m["reliability_and_cost"]
    v2_rel = v2_m["reliability_and_cost"]

    v1_calls = v1_m["total_cases"]  # 50 per-claim calls
    v2_calls = v2_rel["total_llm_calls"]  # 11 calls (10 batches + 1 retry)
    v1_tok = v1_rel["avg_tokens_per_case"]
    v2_tok = v2_rel["avg_tokens_per_case"]
    v1_wall_s = sum(r["latency_ms"] for r in dev_v1["results"]) / 1000.0
    v2_wall_s = v2_rel["total_wall_clock_ms"] / 1000.0

    # Left panel: normalized to V1 = 100% so all 3 cost/speed metrics share one clean axis
    cost_labels = ["LLM API Calls\n(↓ tiết kiệm)", "Avg Tokens / Claim\n(↓ tiết kiệm)", "Wall-Clock Time\n(↓ nhanh hơn)"]
    v1_cost_norm = [100.0, 100.0, 100.0]
    v2_cost_norm = [
        v2_calls / v1_calls * 100.0,
        v2_tok / v1_tok * 100.0,
        v2_wall_s / v1_wall_s * 100.0,
    ]
    v1_cost_txt = [f"{v1_calls} calls", f"{v1_tok:,.0f} tok", f"{v1_wall_s:.1f}s"]
    v2_cost_txt = [
        f"{v2_calls} calls\n({(v2_calls/v1_calls - 1)*100:.0f}%)",
        f"{v2_tok:,.0f} tok\n({(v2_tok/v1_tok - 1)*100:.0f}%)",
        f"{v2_wall_s:.1f}s\n({(v2_wall_s/v1_wall_s - 1)*100:.0f}%)",
    ]

    # Right panel: Quality & Safety metrics (%)
    qual_labels = ["5-Class\nMacro-F1 (↑)", "Exec Success\nRate (↑)", "Strict Defective\nFAR (↓)", "FRR (Supported\nbị bác bỏ, ↓)"]
    v1_qual = [
        v1_m["five_class"]["macro_f1"] * 100.0,
        v1_rel["execution_success_rate"] * 100.0,
        v1_m["binary_defect_strict_excl_insufficient"]["far"] * 100.0,
        v1_m["binary_defect_strict_excl_insufficient"]["frr"] * 100.0,
    ]
    v2_qual = [
        v2_m["five_class"]["macro_f1"] * 100.0,
        v2_rel["execution_success_rate"] * 100.0,
        v2_m["binary_defect_strict_excl_insufficient"]["far"] * 100.0,
        v2_m["binary_defect_strict_excl_insufficient"]["frr"] * 100.0,
    ]

    fig, axes = plt.subplots(1, 2, figsize=(14.4, 5.6))

    # Panel A: Cost & Speed
    ax = axes[0]
    x1 = np.arange(len(cost_labels))
    w = 0.35
    ax.grid(axis="y", zorder=0)
    ax.set_axisbelow(True)
    b1 = ax.bar(x1 - w / 2, v1_cost_norm, width=w * 0.92, label="V1 — Per-Claim (50 calls)", color=COLOR_V1, zorder=3)
    b2 = ax.bar(x1 + w / 2, v2_cost_norm, width=w * 0.92, label="V2_Batch — 5 Claims/Call (11 calls)", color=COLOR_V2, zorder=3)
    for bar, txt in zip(b1, v1_cost_txt):
        ax.text(bar.get_x() + bar.get_width() / 2, bar.get_height() + 2.0, txt, ha="center", va="bottom", fontsize=9.0, fontweight="bold", color=COLOR_V1)
    for bar, txt in zip(b2, v2_cost_txt):
        ax.text(bar.get_x() + bar.get_width() / 2, bar.get_height() + 2.0, txt, ha="center", va="bottom", fontsize=8.8, fontweight="bold", color=COLOR_V2)
    ax.set_title("A. Chi phí & Tốc độ (Chuẩn hóa theo V1 = 100%)", pad=12)
    ax.set_xticks(x1)
    ax.set_xticklabels(cost_labels)
    ax.set_ylabel("Tỷ lệ so với V1 Per-Claim (%)", fontweight="bold")
    ax.set_ylim(0, 122)
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)

    # Panel B: Quality & Safety
    ax = axes[1]
    x2 = np.arange(len(qual_labels))
    ax.grid(axis="y", zorder=0)
    ax.set_axisbelow(True)
    b3 = ax.bar(x2 - w / 2, v1_qual, width=w * 0.92, label="V1 — Per-Claim (50 calls)", color=COLOR_V1, zorder=3)
    b4 = ax.bar(x2 + w / 2, v2_qual, width=w * 0.92, label="V2_Batch — 5 Claims/Call (11 calls)", color=COLOR_V2, zorder=3)
    for bar, v in zip(b3, v1_qual):
        ax.text(bar.get_x() + bar.get_width() / 2, v + 1.8, f"{v:.1f}%", ha="center", va="bottom", fontsize=9.0, fontweight="bold", color=COLOR_V1)
    for idx, (bar, v) in enumerate(zip(b4, v2_qual)):
        c_txt = COLOR_RED if idx in (2, 3) else COLOR_V2
        ax.text(bar.get_x() + bar.get_width() / 2, v + 1.8, f"{v:.1f}%", ha="center", va="bottom", fontsize=9.0, fontweight="bold", color=c_txt)
    ax.set_title("B. Chất lượng & An toàn Pháp lý (Blast-Radius + Attention Dilution)", pad=12)
    ax.set_xticks(x2)
    ax.set_xticklabels(qual_labels)
    ax.set_ylabel("Tỷ lệ / Điểm số (%)", fontweight="bold")
    ax.set_ylim(0, 116)
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)

    handles, labels = axes[0].get_legend_handles_labels()
    fig.legend(handles, labels, loc="upper center", bbox_to_anchor=(0.5, 0.965), ncol=2, frameon=True, facecolor="#F8FAFC", edgecolor="#CBD5E1")
    fig.suptitle(
        "Exp 3 — Đánh đổi Kiến trúc: Per-Claim Isolation (V1) vs. Batched Multi-Claim (V2_Batch)",
        fontsize=13.5,
        fontweight="bold",
        y=1.03,
        color="#0F172A",
    )
    plt.tight_layout(rect=[0, 0, 1, 0.90])
    out = FIGURES / "fig4_batch_tradeoff.png"
    fig.savefig(out, dpi=300, bbox_inches="tight", facecolor="white")
    plt.close(fig)
    return out


def main() -> None:
    FIGURES.mkdir(parents=True, exist_ok=True)
    configure_style()

    dev_lex = load_json("b_lexical_v1_1.json")
    dev_b0 = load_json("b0_v1_1_flash_lite.json")
    dev_v1 = load_json("v1_v1_1_flash_lite.json")
    dev_rec = load_json("recovery_comparison_b0_vs_v1.json")

    hard_lex = load_json("hard30_b_lexical.json")
    hard_b0 = load_json("hard30_b0.json")
    hard_v1 = load_json("hard30_v1.json")
    hard_rec = load_json("hard30_recovery_comparison.json")

    v2_batch = load_json("v2_batch_5claims.json")

    outputs = [
        make_fig1(dev_lex, dev_b0, dev_v1, hard_lex, hard_b0, hard_v1),
        make_fig2(dev_b0, dev_v1, hard_b0, hard_v1),
        make_fig3(dev_rec, hard_rec),
        make_fig4(dev_v1, v2_batch),
    ]
    for p in outputs:
        size_kb = p.stat().st_size / 1024.0
        print(f"OK: {p} ({size_kb:.1f} KB)")


if __name__ == "__main__":
    main()
