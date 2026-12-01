"""
Retrieval Component Benchmark Runner
====================================
Đánh giá độc lập chất lượng của tầng Retrieval (BM25 Sparse / Dense / Hybrid)
trên cơ sở dữ liệu văn bản pháp luật Supabase mà không phụ thuộc vào LLM Agent.

Metrics tính toán:
    - Hit@1, Hit@3, Hit@5, Hit@10 (Tỷ lệ tìm thấy điều luật kỳ vọng trong Top K)
    - MRR (Mean Reciprocal Rank - thứ hạng nghịch đảo trung bình)
    - Precision@K (Tỷ lệ chunk trúng / tổng chunk trong Top K)
    - Retrieval Latency (ms) theo từng chế độ tìm kiếm

Usage:
    # 1. Chạy đánh giá retrieval BM25 trên 50 test case IP chuẩn:
    python tests/evaluation/benchmark_retrieval.py

    # 2. Chạy với top_k tùy chọn:
    python tests/evaluation/benchmark_retrieval.py --top-k 10

    # 3. Lọc theo category:
    python tests/evaluation/benchmark_retrieval.py --category direct_lookup
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import sys
import time
from datetime import date, datetime
from pathlib import Path
from typing import Any

from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parents[2]
load_dotenv(PROJECT_ROOT / ".env")

from src.applications.tillegal.retrieval.contracts import RetrievalMode, RetrievalRequest
from src.core.config import load_settings
from src.retrieval_bootstrap import create_retrieval_service

DEFAULT_DATASET = PROJECT_ROOT / "tests" / "evaluation" / "datasets" / "golden_ip_benchmark.json"
RESULTS_DIR = PROJECT_ROOT / "tests" / "evaluation" / "results"
DEFAULT_USAGE_POLICIES = ("EXPERIMENTAL_ONLY", "public")


_ARTICLE_NODE_PATTERN = re.compile(r"(?:^|-)article-(\d+)(?:-|$)")


def _expected_article_numbers(expected_articles: list[str]) -> set[str]:
    """Trích số điều từ nhãn dạng 'Điều 93' / 'Điều 119'."""
    numbers: set[str] = set()
    for art in expected_articles:
        match = re.search(r"\d+", art)
        if match:
            numbers.add(match.group())
    return numbers


def check_chunk_relevance(content: str, expected_articles: list[str]) -> bool:
    """Kiểm tra xem nội dung chunk có chứa bất kỳ điều luật kỳ vọng nào không."""
    if not expected_articles:
        return False
    content_lower = content.lower()
    for art in expected_articles:
        if art.lower() in content_lower:
            return True
    return False


def check_evidence_article(evidence: Any, expected_articles: list[str]) -> bool:
    """Khớp điều luật qua literal text HOẶC qua định danh cấu trúc (node/block id).
    Nhiều chunk không nhắc lại 'Điều N' trong text nhưng node_id mang 'article-N'."""
    if not expected_articles:
        return False
    if check_chunk_relevance(evidence.content or "", expected_articles):
        return True
    expected_numbers = _expected_article_numbers(expected_articles)
    if not expected_numbers:
        return False
    found: set[str] = set()
    for field in (evidence.node_id or "", evidence.block_id or ""):
        found.update(_ARTICLE_NODE_PATTERN.findall(field))
    return bool(expected_numbers & found)


# Nhóm văn bản Luật SHTT và các luật sửa đổi (cùng đánh số điều luật nên thay thế được nhau)
SHTT_LAW_FAMILY_PATTERN = re.compile(
    r"luật\s+(50/2005|36/2009|42/2019|07/2022|131/2025)|vbhn-vpqh|hợp nhất luật sở hữu trí tuệ",
    re.IGNORECASE,
)


def build_doc_predicate(expected_doc: str):
    """Trả về predicate(tên_doc, breadcrumb) cho 1 văn bản kỳ vọng trong dataset."""
    label = expected_doc.lower()
    codes = re.findall(r"\d{1,4}/\d{4}", label)

    if "vbhn-vpqh" in label:
        return lambda title, breadcrumb: "vbhn-vpqh" in f"{title} {breadcrumb}".lower()
    if "sở hữu trí tuệ" in label and not codes:
        # "Luật SHTT 2005 (sửa đổi 2009, 2019, 2022)" = cả họ luật SHTT đều chấp nhận
        return lambda title, breadcrumb: SHTT_LAW_FAMILY_PATTERN.search(f"{title} {breadcrumb}") is not None
    if codes:
        def predicate(title: str, breadcrumb: str, codes=tuple(codes)):
            hay = f"{title} {breadcrumb}".lower()
            return any(c in hay for c in codes)

        return predicate
    # Không nhận diện được mã văn bản → chỉ khớp theo từ khóa tên (hơi lỏng nhưng vẫn theo doc)
    keywords = [w for w in re.findall(r"[a-zà-ỹđ0-9]{4,}", label) if w not in {"về", "trong", "lĩnh", "vực"}]

    def keyword_predicate(title: str, breadcrumb: str, keywords=tuple(keywords)):
        hay = f"{title} {breadcrumb}".lower()
        return any(k in hay for k in keywords)

    return keyword_predicate


def build_expected_doc_check(expected_documents: list[str]):
    """Gộp các predicate: chunk chỉ 'relevant' nếu ĐIỀU luật khớp VÀ thuộc 1 văn bản kỳ vọng."""
    predicates = [build_doc_predicate(d) for d in expected_documents]

    def check(title: str, breadcrumb: str) -> bool:
        return any(p(title, breadcrumb) for p in predicates)

    return check


def check_evidence_relevant(
    evidence: Any,
    expected_articles: list[str],
    expected_doc_check,
    strict: bool,
) -> bool:
    """Strict = điều luật khớp + chunk thuộc đúng văn bản kỳ vọng (chống false-positive
    khi nhiều văn bản khác nhau cùng có 'Điều 93')."""
    if not check_evidence_article(evidence, expected_articles):
        return False
    if not strict or expected_doc_check is None:
        return True
    return expected_doc_check(evidence.title or "", evidence.chunk_key or "")


async def evaluate_single_retrieval(
    retrieval_service: Any,
    query: str,
    expected_articles: list[str],
    top_k: int,
    as_of_date_val: date,
    mode: RetrievalMode,
    usage_policies: tuple[str, ...],
    expected_documents: list[str] | None = None,
    strict: bool = True,
) -> dict[str, Any]:
    """Thực hiện một truy vấn tìm kiếm và đo các chỉ số IR."""
    start = time.monotonic()
    req = RetrievalRequest(
        query=query,
        mode=mode,
        top_k=top_k,
        as_of_date=as_of_date_val,
        allowed_usage_policies=usage_policies,
    )
    res = await retrieval_service.search(req)
    latency_ms = round((time.monotonic() - start) * 1000)

    expected_doc_check = build_expected_doc_check(expected_documents or [])

    evidence_list = list(res.evidence)
    first_hit_rank: int | None = None
    relevant_count = 0
    hits_at = {1: False, 3: False, 5: False, 10: False}

    for idx, e in enumerate(evidence_list, start=1):
        is_relevant = check_evidence_relevant(e, expected_articles, expected_doc_check, strict)
        if is_relevant:
            relevant_count += 1
            if first_hit_rank is None:
                first_hit_rank = idx
            for k in [1, 3, 5, 10]:
                if idx <= k:
                    hits_at[k] = True

    reciprocal_rank = 1.0 / first_hit_rank if first_hit_rank is not None else 0.0
    precision_at_k = round(relevant_count / len(evidence_list), 3) if evidence_list else 0.0

    return {
        "status": res.status,
        "evidence_count": len(evidence_list),
        "latency_ms": latency_ms,
        "first_hit_rank": first_hit_rank,
        "reciprocal_rank": reciprocal_rank,
        "precision_at_k": precision_at_k,
        "hits_at": hits_at,
    }


async def run_retrieval_benchmark(
    dataset_path: Path,
    category_filter: str | None,
    top_k: int,
    mode: RetrievalMode,
    concurrency: int,
    dense_model_path: Path | None = None,
    rerank_pool: int | None = None,
    strict: bool = True,
    timeout_seconds: float = 30,
) -> dict[str, Any]:
    settings = load_settings()
    rerank_config = None
    if rerank_pool is not None:
        from src.applications.tillegal.retrieval.reranking_models import RerankConfig

        rerank_config = RerankConfig(enabled=True, candidate_pool=rerank_pool)
    retrieval_service = create_retrieval_service(
        settings.supabase,
        dense_model_path=dense_model_path,
        rerank_config=rerank_config,
        timeout_seconds=timeout_seconds,
    )

    data = json.loads(dataset_path.read_text(encoding="utf-8"))
    raw_cases = data.get("test_cases", [])

    # Chỉ đánh giá các case có expected_articles (bỏ qua negative_test không có điều luật)
    cases = [c for c in raw_cases if c.get("expected_articles")]
    if category_filter:
        cases = [c for c in cases if c.get("category") == category_filter]

    print(f"\n{'='*75}")
    print(f"  Tillegal AI - Retrieval Component Benchmark (IR Metrics)")
    print(f"{'='*75}")
    print(f"  Dataset       : {dataset_path.name}")
    print(f"  Evaluated     : {len(cases)} cases (with expected articles)")
    print(f"  Mode          : {mode.value.upper()}")
    print(f"  Doc matching  : {'STRICT (đúng văn bản kỳ vọng)' if strict else 'LENIENT (chỉ khớp số điều)'}")
    print(f"  Top K         : {top_k}")
    print(f"  Started At    : {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    print(f"{'='*75}\n")

    sem = asyncio.Semaphore(concurrency)

    async def run_one(case):
        async with sem:
            as_of_str = case.get("as_of_date", "2026-11-30")
            as_of_val = date.fromisoformat(as_of_str)
            res = await evaluate_single_retrieval(
                retrieval_service=retrieval_service,
                query=case["query"],
                expected_articles=case.get("expected_articles", []),
                top_k=top_k,
                as_of_date_val=as_of_val,
                mode=mode,
                usage_policies=DEFAULT_USAGE_POLICIES,
                expected_documents=case.get("expected_documents", []),
                strict=strict,
            )
            hit_str = f"Rank={res['first_hit_rank']}" if res["first_hit_rank"] else "MISS"
            status_emoji = "✅" if res["hits_at"].get(min(top_k, 5)) else "❌"
            print(f"  [{case.get('id', 'N/A')}] {status_emoji} {hit_str:<10} RR={res['reciprocal_rank']:.2f}  latency={res['latency_ms']}ms")
            return {
                "id": case.get("id"),
                "category": case.get("category"),
                "query": case.get("query"),
                "expected_articles": case.get("expected_articles"),
                **res,
            }

    results = await asyncio.gather(*[run_one(c) for c in cases])

    total = len(results)
    if total == 0:
        print("Không có test case nào phù hợp để đánh giá.")
        return {}

    # Tổng hợp chỉ số
    hit_1 = sum(1 for r in results if r["hits_at"][1]) / total
    hit_3 = sum(1 for r in results if r["hits_at"][3]) / total
    hit_5 = sum(1 for r in results if r["hits_at"][5]) / total
    hit_10 = sum(1 for r in results if r["hits_at"][10]) / total
    mean_mrr = sum(r["reciprocal_rank"] for r in results) / total
    avg_precision = sum(r["precision_at_k"] for r in results) / total
    avg_latency = sum(r["latency_ms"] for r in results) / total

    # Phân nhóm theo category
    by_category: dict[str, Any] = {}
    for r in results:
        cat = r["category"]
        if cat not in by_category:
            by_category[cat] = {"total": 0, "hits_5": 0, "rr_sum": 0.0}
        by_category[cat]["total"] += 1
        if r["hits_at"][5]:
            by_category[cat]["hits_5"] += 1
        by_category[cat]["rr_sum"] += r["reciprocal_rank"]

    cat_summary = {}
    for cat, v in by_category.items():
        cat_summary[cat] = {
            "total": v["total"],
            "hit_at_5_rate": round(v["hits_5"] / v["total"], 3),
            "mrr": round(v["rr_sum"] / v["total"], 3),
        }

    summary = {
        "run_at": datetime.now().isoformat(),
        "dataset": str(dataset_path),
        "mode": mode.value,
        "top_k": top_k,
        "rerank_pool": rerank_pool,
        "total_cases": total,
        "hit_at_1": round(hit_1, 3),
        "hit_at_3": round(hit_3, 3),
        "hit_at_5": round(hit_5, 3),
        "hit_at_10": round(hit_10, 3),
        "mean_reciprocal_rank": round(mean_mrr, 3),
        "avg_precision_at_k": round(avg_precision, 3),
        "avg_latency_ms": round(avg_latency, 1),
        "by_category": cat_summary,
    }

    print(f"\n{'='*75}")
    print(f"  RETRIEVAL METRICS SUMMARY")
    print(f"{'='*75}")
    print(f"  Hit@1 Rate        : {summary['hit_at_1']:.1%}")
    print(f"  Hit@3 Rate        : {summary['hit_at_3']:.1%}")
    print(f"  Hit@5 Rate        : {summary['hit_at_5']:.1%}")
    print(f"  Hit@10 Rate       : {summary['hit_at_10']:.1%}")
    print(f"  MRR (Mean RR)     : {summary['mean_reciprocal_rank']}")
    print(f"  Avg Precision@K   : {summary['avg_precision_at_k']:.1%}")
    print(f"  Avg Latency       : {summary['avg_latency_ms']} ms")
    print(f"\n  By Category (Hit@5 & MRR):")
    for cat, v in cat_summary.items():
        print(f"    {cat:<25} Hit@5={v['hit_at_5_rate']:.1%}  MRR={v['mrr']}  (n={v['total']})")
    print(f"{'='*75}\n")

    return {"summary": summary, "results": results}


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    if hasattr(sys.stderr, "reconfigure"):
        sys.stderr.reconfigure(encoding="utf-8")

    parser = argparse.ArgumentParser(description="Tillegal AI - Retrieval Component Benchmark")
    parser.add_argument("--dataset", type=Path, default=DEFAULT_DATASET)
    parser.add_argument("--category", default=None)
    parser.add_argument("--top-k", type=int, default=10)
    parser.add_argument("--mode", choices=["bm25", "dense", "hybrid"], default="bm25")
    parser.add_argument("--concurrency", type=int, default=2)
    parser.add_argument(
        "--timeout",
        type=float,
        default=30,
        help="Retrieval timeout per query in seconds (mặc định 30). Tăng lên khi Supabase chậm để tránh FAILED giả.",
    )
    parser.add_argument(
        "--dense-model",
        type=Path,
        default=None,
        help="Đường dẫn checkpoint local Dense query encoder (bắt buộc cho --mode dense/hybrid). "
        "Ví dụ: ~/.cache/huggingface/hub/models--intfloat--multilingual-e5-small/snapshots/<hash>",
    )
    parser.add_argument(
        "--rerank",
        type=int,
        default=None,
        metavar="POOL",
        help="Bật cross-encoder reranker với candidate pool = POOL (ví dụ 50). "
        "Retrieve top-POOL rồi rerank về top-k.",
    )
    parser.add_argument(
        "--lenient",
        action="store_true",
        help="Tắt matching theo văn bản (chỉ đếm hit theo số điều luật như bản cũ). "
        "Mặc định: STRICT — chunk phải thuộc 1 văn bản trong expected_documents.",
    )
    parser.add_argument("--output", type=Path, default=None)
    args = parser.parse_args()

    mode_map = {
        "bm25": RetrievalMode.BM25,
        "dense": RetrievalMode.DENSE,
        "hybrid": RetrievalMode.HYBRID,
    }

    report = asyncio.run(
        run_retrieval_benchmark(
            dataset_path=args.dataset,
            category_filter=args.category,
            top_k=args.top_k,
            mode=mode_map[args.mode],
            concurrency=args.concurrency,
            dense_model_path=args.dense_model,
            rerank_pool=args.rerank,
            strict=not args.lenient,
            timeout_seconds=args.timeout,
        )
    )

    if report:
        if args.output:
            out_path = args.output
        else:
            RESULTS_DIR.mkdir(parents=True, exist_ok=True)
            timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            out_path = RESULTS_DIR / f"retrieval_benchmark_{args.mode}_{timestamp}.json"
        out_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"  Results saved → {out_path}\n")


if __name__ == "__main__":
    main()
