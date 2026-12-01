"""
Offline LLM-as-a-Judge Pass
===========================
Chấm điểm LLM Judge cho các kết quả benchmark ĐÃ CHẠY XONG, không cần gọi lại
Consultation API. Chỉ đọc file kết quả + dataset, gọi Gemini với pacing an toàn
để tránh vơi rate limit.

Usage:
    python tests/evaluation/offline_judge.py --input tests/evaluation/results/benchmark_ip_cases_run_XXXX.json
    python tests/evaluation/offline_judge.py --input results.json --delay 8 --model gemini-3.5-flash-lite
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
from datetime import datetime
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PROJECT_ROOT))

from tests.evaluation.run_benchmark import (  # noqa: E402
    DEFAULT_DATASET,
    score_with_llm_judge,
)


async def run_offline_judge(
    input_path: Path,
    dataset_path: Path,
    model: str,
    delay_seconds: float,
    only_missing: bool,
) -> None:
    report = json.loads(input_path.read_text(encoding="utf-8"))
    dataset = json.loads(dataset_path.read_text(encoding="utf-8"))

    # Ground truth map: id -> ground_truth_answer
    truth_by_id: dict[str, str] = {}
    for case in dataset.get("test_cases", []):
        if case.get("ground_truth_answer"):
            truth_by_id[case["id"]] = case["ground_truth_answer"]
        for turn in case.get("turns", []):
            if turn.get("ground_truth_answer"):
                truth_by_id[f"{case['id']}#{turn['turn_index']}"] = turn["ground_truth_answer"]

    results = report.get("results", [])
    todo = []
    for r in results:
        status_ok = r.get("api_meta", {}).get("status_code") == 200
        has_content = bool(r.get("full_content")) and not r["full_content"].startswith("[API_ERROR")
        truth = truth_by_id.get(r["id"])
        already = r.get("llm_judge", {}).get("enabled") or r.get("scores", {}).get("llm_judge_overall") is not None
        if status_ok and has_content and truth and (not only_missing or not already):
            todo.append(r)

    print(f"  Offline LLM Judge: {len(todo)}/{len(results)} case can cham")
    print(f"  Model: {model} | Delay: {delay_seconds}s")
    print()

    judged = 0
    for idx, r in enumerate(todo, start=1):
        start = time.monotonic()
        judge = await score_with_llm_judge(
            query=r["query"],
            ground_truth=truth_by_id[r["id"]],
            response_text=r["full_content"],
            citations=_citations_from_content(r),
            model=model,
        )
        elapsed = round(time.monotonic() - start, 1)

        if judge.get("enabled"):
            r.setdefault("scores", {})["llm_judge_overall"] = judge.get("overall_score")
            r["llm_judge"] = judge
            verdict = judge.get("verdict_reason", "")[:100]
            print(f"  [{idx}/{len(todo)}] {r['id']}  judge={judge.get('overall_score')}/5  ({elapsed}s)  {verdict}")
        else:
            r.setdefault("llm_judge", {})["enabled"] = False
            r["llm_judge"]["note"] = judge.get("note", "unknown")
            print(f"  [{idx}/{len(todo)}] {r['id']}  JUDGE SKIPPED: {judge.get('note')}")

        # Luu tien do de khong mat du lieu khi bi giua chung
        report["summary"]["offline_judge_at"] = datetime.now().isoformat()
        _resummarize(report)
        input_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        judged += 1

        if idx < len(todo):
            await asyncio.sleep(delay_seconds)

    print(f"\n  Done: {judged} case judged. Saved -> {input_path}")


def _citations_from_content(r: dict) -> list[dict]:
    """Trich citations tu ket qua luu hoac tu phan 'Nguon tham khảo' trong content."""
    meta = r.get("api_meta") or {}
    if meta.get("citations_count"):
        # Ket qua benchmark khong luu citations chi tiet -> tra rong, judge tu doc content
        return []
    return []


def _resummarize(report: dict) -> None:
    """Cap nhat avg_llm_judge_score trong summary sau khi cham offline."""
    scores = [r["scores"]["llm_judge_overall"] for r in report.get("results", [])
              if r.get("scores", {}).get("llm_judge_overall") is not None]
    if scores:
        report["summary"]["avg_llm_judge_score"] = round(sum(scores) / len(scores), 2)


def main() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")

    parser = argparse.ArgumentParser(description="Offline LLM-as-a-Judge cho benchmark results")
    parser.add_argument("--input", type=Path, required=True, help="File ket qua benchmark JSON")
    parser.add_argument("--dataset", type=Path, default=DEFAULT_DATASET)
    parser.add_argument("--model", default="gemini-3.5-flash-lite")
    parser.add_argument("--delay", type=float, default=8.0, help="Nghi giua cac call (chong rate limit)")
    parser.add_argument("--only-missing", action="store_true", help="Chi cham case chua co judge score")
    args = parser.parse_args()

    asyncio.run(
        run_offline_judge(
            input_path=args.input,
            dataset_path=args.dataset,
            model=args.model,
            delay_seconds=args.delay,
            only_missing=args.only_missing,
        )
    )


if __name__ == "__main__":
    main()
