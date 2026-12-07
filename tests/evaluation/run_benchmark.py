"""
Golden IP Benchmark Runner (Consultation API & Multi-turn Session)
================================================================
Chạy benchmark đánh giá pipeline Tillegal AI qua HTTP API POST /consultation,
hỗ trợ cả test case đơn lẻ và phiên hội thoại đa lượt (multi-turn session).

Usage:
    # 1. Chạy dry-run kiểm tra dataset (không cần bật server):
    python tests/evaluation/run_benchmark.py --dry-run

    # 2. Chạy benchmark 50 câu IP chuẩn (yêu cầu server uvicorn đang chạy):
    python tests/evaluation/run_benchmark.py --api-url http://127.0.0.1:8000/consultation --token my-secret-token

    # 3. Chạy benchmark phiên hội thoại nhiều câu hỏi (multi-turn session dataset):
    python tests/evaluation/run_benchmark.py --dataset tests/evaluation/datasets/golden_ip_multiturn_benchmark.json

    # 4. Chạy chế độ session liên tục trên tập câu hỏi đơn:
    python tests/evaluation/run_benchmark.py --category direct_lookup --session-mode
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

import httpx

if __package__:
    from .legal_matching import matches_document, matches_location
else:
    from legal_matching import matches_document, matches_location


# ---------------------------------------------------------------------------
# Paths & Defaults
# ---------------------------------------------------------------------------
from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parents[2]
load_dotenv(PROJECT_ROOT / ".env")
DEFAULT_DATASET = PROJECT_ROOT / "tests" / "evaluation" / "datasets" / "golden_ip_benchmark.json"
RESULTS_DIR = PROJECT_ROOT / "tests" / "evaluation" / "results"
DEFAULT_API_URL = os.getenv("CONSULTATION_API_URL", "http://127.0.0.1:8000/consultation")
DEFAULT_TOKEN = os.getenv("AI_SERVICE_TOKEN", "test-ai-token")
DEFAULT_AS_OF_DATE = "2026-11-30"


# ---------------------------------------------------------------------------
# Scoring Helpers
# ---------------------------------------------------------------------------

def score_articles(
    response_text: str,
    citations: list[dict[str, Any]] | None,
    expected_articles: list[str],
    expected_clauses: list[str] | None = None,
    expected_documents: list[str] | None = None,
) -> dict[str, Any]:
    """
    Kiểm tra số lượng điều luật và khoản/điểm kỳ vọng xuất hiện trong văn bản trả lời
    HOẶC trong mảng citations có cấu trúc từ Consultation API.
    Đồng thời tính toán Citation Precision (độ chuẩn xác của danh mục trích dẫn).
    """
    if not expected_articles:
        return {
            "hit": None,
            "found": [],
            "missing": [],
            "score": None,
            "citation_precision": None,
            "clauses_found": [],
            "clauses_missing": [],
            "clause_score": None,
            "note": "no expected articles (negative_test or open question)",
        }

    citation_refs = []
    for citation in citations or []:
        title = citation.get("documentTitle") or ""
        if not expected_documents or any(matches_document(label, title) for label in expected_documents):
            citation_refs.append(citation.get("articleReference") or "")
    total_citations = len(citations or [])
    supported = sum(any(matches_location(label, ref) for label in expected_articles) for ref in citation_refs)
    citation_precision = supported / total_citations if total_citations else 0.0
    found = [label for label in expected_articles if any(matches_location(label, ref) for ref in citation_refs)]
    missing = [label for label in expected_articles if label not in found]

    score = len(found) / len(expected_articles) if expected_articles else 0.0

    # Đánh giá cấp Khoản / Điểm chi tiết (nếu có nhãn expected_clauses)
    clauses_found = []
    clauses_missing = []
    clause_score = None
    if expected_clauses:
        for clause in expected_clauses:
            if any(matches_location(clause, ref) for ref in citation_refs):
                clauses_found.append(clause)
            else:
                clauses_missing.append(clause)
        clause_score = round(len(clauses_found) / len(expected_clauses), 2)

    return {
        "hit": score >= 0.5,
        "found": found,
        "missing": missing,
        "score": round(score, 2),
        "citation_precision": citation_precision,
        "total_citations": total_citations,
        "clauses_found": clauses_found,
        "clauses_missing": clauses_missing,
        "clause_score": clause_score,
    }


def score_factual_claims(response_text: str, claims: list[str]) -> dict[str, Any]:
    """
    Kiểm tra độ trùng khớp từ khoá của các factual claims kỳ vọng.
    Mỗi claim đạt nếu >= 60% từ khóa nội dung (độ dài > 3) xuất hiện trong phản hồi.
    """
    if not claims:
        return {"score": None, "details": [], "note": "no claims"}

    answer = re.split(r"(?im)^\s*(?:Nguồn tham khảo|Kết quả kiểm chứng|Giới hạn)\s*:?\s*$", response_text, maxsplit=1)[0]
    response_lower = answer.casefold()
    if response_lower.strip().endswith("chưa có đủ căn cứ để tạo câu trả lời."):
        response_lower = ""
    # Normalize durations only: do not rewrite dates, law numbers or article numbers.
    duration_words = {"bảy mươi lăm": 75, "một trăm": 100, "hai mươi lăm": 25,
                      "mười lăm": 15, "năm mươi": 50, "năm": 5}
    duration_words.update({"mười": 10, "hai mươi": 20, "ba": 3, "hai": 2, "một": 1})
    for word, number in sorted(duration_words.items(), key=lambda item: -len(item[0])):
        response_lower = re.sub(rf"\b{word} (?=(?:năm|tháng|tuần|ngày)\b)", f"{number} ", response_lower)
    response_lower = re.sub(r"\b0+(\d+)\s+(năm|tháng|tuần|ngày)\b", r"\1 \2", response_lower)
    response_words = set(re.findall(r"\w+", response_lower))
    details = []
    hits = 0
    missing_durations = []

    for claim in claims:
        words = [w for w in re.findall(r"\w+", claim.casefold()) if len(w) > 3 or w.isdecimal()]
        if not words:
            details.append({"claim": claim, "hit": False, "note": "too short to check"})
            continue
        matched = sum(w in response_words for w in words)
        ratio = matched / len(words)
        durations = re.findall(r"\b\d+\s+(?:năm|tháng|tuần|ngày)\b", claim.casefold())
        absent = [duration for duration in durations if not re.search(rf"\b{duration}\b", response_lower)]
        missing_durations.extend(absent)
        hit = ratio >= 0.6 and not absent
        if hit:
            hits += 1
        details.append({"claim": claim[:80], "hit": hit, "ratio": round(ratio, 2)})

    score = hits / len(claims)
    return {"score": round(score, 2), "details": details, "missing_durations": missing_durations}


def score_refusal_or_clarification(
    response_text: str,
    category: str,
    workflow_status: str | None = None,
) -> dict[str, Any]:
    """
    Đánh giá trường hợp negative_test hoặc câu hỏi cần làm rõ:
    - Nếu API trả workflow_status = CLARIFICATION_REQUIRED -> đạt chuẩn.
    - Nếu câu trả lời có tín hiệu từ chối/nêu rõ khoảng trống pháp lý -> đạt chuẩn.
    """
    if workflow_status != "CLARIFICATION_REQUIRED" and category != "clarify":
        return {}

    if workflow_status == "CLARIFICATION_REQUIRED":
        return {
            "appropriate_refusal_or_clarification": True,
            "reason": "workflow_status=CLARIFICATION_REQUIRED",
        }

    refusal_signals = [
        "không có", "không tồn tại", "không được quy định", "ngoài phạm vi",
        "không thể", "không phải", "không có quy định", "pháp luật không",
        "không được bảo hộ", "khoảng trống pháp lý", "chưa được quy định",
        "không có thẩm quyền", "không bắt buộc", "không thể đăng ký", "chưa đủ căn cứ",
    ]
    response_lower = response_text.lower()
    matched_signals = [s for s in refusal_signals if s in response_lower]
    appropriate = len(matched_signals) >= 1
    return {
        "appropriate_refusal_or_clarification": appropriate,
        "matched_signals": matched_signals[:5],
    }


async def score_with_llm_judge(
    query: str,
    ground_truth: str | None,
    response_text: str,
    citations: list[dict[str, Any]],
    api_key: str | None = None,
    model: str = "gemini-3.5-flash-lite",
) -> dict[str, Any]:
    """
    Sử dụng LLM as a Judge độc lập để đánh giá chất lượng câu trả lời
    so sánh với Ground Truth và trích dẫn điều luật.
    """
    if not ground_truth or not response_text or response_text.startswith("[DRY RUN"):
        return {"enabled": False, "note": "dry_run or missing ground_truth"}

    key = api_key or os.getenv("GOOGLE_API_KEY", "")
    if not key.strip():
        return {"enabled": False, "note": "no GOOGLE_API_KEY"}

    try:
        from litellm import acompletion

        prompt = f"""Bạn là một Giám khảo Pháp lý (Legal AI Judge) độc lập và khách quan.
Hãy đánh giá câu trả lời của Trợ lý AI Pháp lý đối với câu hỏi so với Đáp án chuẩn (Ground Truth).

[CÂU HỎI]: {query}

[ĐÁP ÁN CHUẨN (GROUND TRUTH)]:
{ground_truth}

[CÂU TRẢ LỜI CỦA TRỢ LÝ AI]:
{response_text}

[TRÍCH DẪN ĐIỀU LUẬT TỪ AI]:
{json.dumps(citations, ensure_ascii=False)}

Hãy chấm điểm theo thang điểm 1.0 đến 5.0 cho 3 tiêu chí:
1. correctness (tính chính xác pháp lý, có viện dẫn đúng điều luật và nội dung quy định không?)
2. faithfulness (tính căn cứ, không bịa đặt hoặc suy diễn vượt quá luật định)
3. completeness (tính đầy đủ của câu trả lời so với yêu cầu của câu hỏi)

Trả về định dạng JSON duy nhất như sau:
{{
  "correctness": 5.0,
  "faithfulness": 5.0,
  "completeness": 5.0,
  "overall_score": 5.0,
  "passed": true,
  "verdict_reason": "Giải thích ngắn gọn 1-2 câu"
}}
"""
        resp = await acompletion(
            model=f"gemini/{model}",
            api_key=key,
            messages=[{"role": "user", "content": prompt}],
            response_format={"type": "json_object"},
            timeout=30,
        )
        data = json.loads(resp.choices[0].message.content)
        data["enabled"] = True
        return data
    except Exception as exc:
        return {
            "enabled": False,
            "note": f"exception: {exc}",
            "error": str(exc),
        }


# ---------------------------------------------------------------------------
# API Client (Option 1: POST /consultation)
# ---------------------------------------------------------------------------

async def call_consultation_api(
    client: httpx.AsyncClient,
    api_url: str,
    token: str,
    prompt: str,
    history: list[dict[str, str]] | None = None,
    as_of_date: str = DEFAULT_AS_OF_DATE,
    workflow_mode: str = "multi_agent",
    timeout: float = 240.0,
    max_retries: int = 4,
    retry_backoff_seconds: float = 45.0,
) -> dict[str, Any]:
    """
    Gửi request chuẩn tới POST /consultation của Tillegal AI Service.
    Retry với backoff cho các lỗi retryable: 502/503/504/500 (quota, model
    tạm thời không khả dụng, timeout nội bộ) — tránh chết hàng loạt khi
    Gemini rate-limit.
    """
    headers = {
        "Content-Type": "application/json; charset=utf-8",
        "X-AI-Service-Token": token,
        "X-Request-ID": f"bench-{uuid4().hex[:8]}",
    }
    payload = {
        "prompt": prompt,
        "workflow_mode": workflow_mode,
        "history": history or [],
        "as_of_date": as_of_date,
    }

    result: dict[str, Any] | None = None
    for attempt in range(1, max_retries + 1):
        result = await _post_consultation_once(client, api_url, headers, payload, timeout)
        if result.get("success"):
            return result
        if attempt < max_retries:
            wait = retry_backoff_seconds * attempt
            print(f"    [retry {attempt}/{max_retries - 1}] {result.get('error_code')} -> chờ {wait:.0f}s...")
            await asyncio.sleep(wait)
    assert result is not None
    return result


async def _post_consultation_once(
    client: httpx.AsyncClient,
    api_url: str,
    headers: dict[str, str],
    payload: dict[str, Any],
    timeout: float,
) -> dict[str, Any]:
    try:
        resp = await client.post(api_url, headers=headers, json=payload, timeout=timeout)
        data = resp.json()
        if resp.status_code == 200:
            return {
                "success": True,
                "status_code": resp.status_code,
                "content": data.get("content", ""),
                "citations": data.get("citations", []),
                "workflow_status": data.get("workflow_status"),
                "verification_status": data.get("verification_status"),
                "verification_overall_status": data.get("verification_overall_status"),
                "stop_reason": data.get("stop_reason"),
                "history_used": data.get("history_used", False),
            }
        else:
            err = data.get("error", {})
            return {
                "success": False,
                "status_code": resp.status_code,
                "error_code": err.get("code", f"HTTP_{resp.status_code}"),
                "error_message": err.get("message", resp.text),
                "content": f"[API_ERROR {resp.status_code}] {err.get('message', resp.text)}",
                "citations": [],
            }
    except httpx.TimeoutException:
        return {
            "success": False,
            "status_code": 504,
            "error_code": "CLIENT_TIMEOUT",
            "error_message": f"Request timeout after {timeout}s",
            "content": f"[API_TIMEOUT] Request timeout after {timeout}s",
            "citations": [],
        }
    except Exception as exc:
        return {
            "success": False,
            "status_code": 500,
            "error_code": "CONNECTION_ERROR",
            "error_message": str(exc),
            "content": f"[CONNECTION_ERROR] {exc}",
            "citations": [],
        }


# ---------------------------------------------------------------------------
# Evaluation Functions
# ---------------------------------------------------------------------------

async def evaluate_single_turn(
    client: httpx.AsyncClient | None,
    api_url: str,
    token: str,
    query: str,
    history: list[dict[str, str]],
    expected_articles: list[str],
    expected_claims: list[str],
    category: str,
    as_of_date: str,
    dry_run: bool,
    ground_truth: str | None = None,
    expected_clauses: list[str] | None = None,
    use_llm_judge: bool = False,
    llm_judge_model: str = "gemini-3.5-flash-lite",
    expected_documents: list[str] | None = None,
    expected_behavior: str = "answer",
) -> dict[str, Any]:
    """Đánh giá 1 lượt hỏi đáp (turn)."""
    start = time.monotonic()

    if dry_run or client is None:
        api_res = {
            "success": True,
            "content": f"[DRY RUN] Phản hồi giả lập cho câu hỏi: {query[:60]}...",
            "citations": [
                {
                    "id": "R1",
                    "documentTitle": "Luật Sở hữu trí tuệ",
                    "articleReference": expected_articles[0] if expected_articles else "Điều 1",
                }
            ],
            "workflow_status": "COMPLETED",
            "verification_status": "COMPLETE",
            "verification_overall_status": "VERIFIED",
            "history_used": len(history) > 0,
        }
        latency_ms = 10
    else:
        api_res = await call_consultation_api(
            client=client,
            api_url=api_url,
            token=token,
            prompt=query,
            history=history,
            as_of_date=as_of_date,
        )
        latency_ms = round((time.monotonic() - start) * 1000)

    content = api_res.get("content", "")
    citations = api_res.get("citations", [])

    articles_res = score_articles(content, citations, expected_articles, expected_clauses, expected_documents)
    claims_res = score_factual_claims(content.split("Nguồn tham khảo", 1)[0], expected_claims)
    refusal_res = score_refusal_or_clarification(content, expected_behavior, api_res.get("workflow_status"))

    # Đánh giá bằng LLM as a Judge (nếu bật)
    llm_judge_res = {}
    if use_llm_judge and not dry_run and ground_truth and api_res.get("success", False):
        llm_judge_res = await score_with_llm_judge(
            query=query,
            ground_truth=ground_truth,
            response_text=content,
            citations=citations,
            model=llm_judge_model,
        )

    scores = []
    if articles_res.get("score") is not None:
        scores.append(articles_res["score"])
    if claims_res.get("score") is not None:
        scores.append(claims_res["score"])
    composite = round(sum(scores) / len(scores), 3) if scores else None

    success = bool(api_res.get("success"))
    if expected_behavior == "clarify":
        passed = success and api_res.get("workflow_status") == "CLARIFICATION_REQUIRED"
    else:
        passed = (
            success and composite is not None and composite >= 0.6
            and api_res.get("workflow_status") != "CLARIFICATION_REQUIRED"
            and (not expected_articles or articles_res["citation_precision"] > 0)
            and (not expected_clauses or articles_res["clause_score"] == 1)
            and (not expected_claims or claims_res["score"] >= 0.6)
            and not claims_res.get("missing_durations")
        )

    status = "PASS" if passed else "FAIL"
    if not success:
        status = "API_ERROR"
    elif not dry_run and use_llm_judge:
        if not llm_judge_res.get("enabled") or not isinstance(llm_judge_res.get("passed"), bool):
            status = "JUDGE_ERROR"
        elif not llm_judge_res["passed"]:
            status = "FAIL"
    passed = status == "PASS"
    return {
        "status": status,
        "query": query,
        "response_preview": content[:300] + ("..." if len(content) > 300 else ""),
        "full_content": content,
        "latency_ms": latency_ms,
        "api_meta": {
            "success": api_res.get("success", False),
            "status_code": api_res.get("status_code"),
            "error_code": api_res.get("error_code"),
            "workflow_status": api_res.get("workflow_status"),
            "verification_status": api_res.get("verification_status"),
            "verification_overall_status": api_res.get("verification_overall_status"),
            "history_used": api_res.get("history_used", False),
            "citations_count": len(citations),
        },
        "scores": {
            "composite": composite,
            "article_recall": articles_res.get("score"),
            "clause_recall": articles_res.get("clause_score"),
            "citation_precision": articles_res.get("citation_precision"),
            "claim_coverage": claims_res.get("score"),
            "llm_judge_overall": llm_judge_res.get("overall_score") if llm_judge_res.get("enabled") else None,
        },
        "article_check": articles_res,
        "claim_check": claims_res,
        "refusal_check": refusal_res,
        "llm_judge": llm_judge_res,
        "passed": passed,
    }


async def evaluate_case(
    case: dict[str, Any],
    client: httpx.AsyncClient | None,
    api_url: str,
    token: str,
    as_of_date: str,
    dry_run: bool,
    external_history: list[dict[str, str]] | None = None,
    use_llm_judge: bool = False,
    llm_judge_model: str = "gemini-3.5-flash-lite",
) -> dict[str, Any]:
    """
    Đánh giá một test case:
    - Nếu case có trường "turns": Đánh giá trọn vẹn 1 multi-turn session qua nhiều lượt.
    - Nếu case là single-turn ("query"): Đánh giá lượt đơn (có thể kế thừa external_history nếu chạy session-mode).
    """
    case_id = case.get("id", "UNKNOWN")
    category = case.get("category", "general")
    case_as_of = case.get("as_of_date", as_of_date)

    # Trường hợp 1: Multi-turn Session Dataset (nhiều câu hỏi trong cùng phiên)
    if "turns" in case:
        session_history: list[dict[str, str]] = []
        turn_results = []
        session_scores = []
        session_latency = 0
        all_passed = True

        for turn_idx, turn in enumerate(case["turns"], start=1):
            t_query = turn["query"]
            t_articles = turn.get("expected_articles", [])
            t_clauses = turn.get("expected_clauses", [])
            t_claims = turn.get("key_factual_claims", [])
            t_cat = turn.get("category", category)
            t_ground_truth = turn.get("ground_truth_answer")
            t_as_of = turn.get("as_of_date", case_as_of)

            turn_res = await evaluate_single_turn(
                client=client,
                api_url=api_url,
                token=token,
                query=t_query,
                history=session_history,
                expected_articles=t_articles,
                expected_documents=turn.get("expected_documents", []),
                expected_behavior=turn.get("expected_behavior", "answer"),
                expected_claims=t_claims,
                category=t_cat,
                as_of_date=t_as_of,
                dry_run=dry_run,
                ground_truth=t_ground_truth,
                expected_clauses=t_clauses,
                use_llm_judge=use_llm_judge,
                llm_judge_model=llm_judge_model,
            )
            turn_res["turn_index"] = turn_idx
            turn_results.append(turn_res)

            if not turn_res["passed"]:
                all_passed = False
            if turn_res["scores"]["composite"] is not None:
                session_scores.append(turn_res["scores"]["composite"])
            session_latency += turn_res["latency_ms"]

            # Cập nhật lịch sử session cho turn tiếp theo
            session_history.append({"role": "user", "content": t_query})
            session_history.append({"role": "assistant", "content": turn_res["full_content"]})

        session_composite = round(sum(session_scores) / len(session_scores), 3) if session_scores else None

        return {
            "id": case_id,
            "category": category,
            "is_multi_turn": True,
            "status": next((t["status"] for t in turn_results if t["status"].endswith("_ERROR")), "PASS" if all_passed else "FAIL"),
            "total_turns": len(case["turns"]),
            "session_description": case.get("description", ""),
            "latency_ms": session_latency,
            "scores": {
                "composite": session_composite,
            },
            "passed": all_passed,
            "turns": turn_results,
        }

    # Trường hợp 2: Single-turn case
    history = external_history if external_history is not None else case.get("history", [])
    single_res = await evaluate_single_turn(
        client=client,
        api_url=api_url,
        token=token,
        query=case["query"],
        history=history,
        expected_articles=case.get("expected_articles", []),
        expected_documents=case.get("expected_documents", []),
        expected_behavior=case.get("expected_behavior", "answer"),
        expected_claims=case.get("key_factual_claims", []),
        category=category,
        as_of_date=case_as_of,
        dry_run=dry_run,
        ground_truth=case.get("ground_truth_answer"),
        expected_clauses=case.get("expected_clauses", []),
        use_llm_judge=use_llm_judge,
        llm_judge_model=llm_judge_model,
    )

    return {
        "id": case_id,
        "category": category,
        "is_multi_turn": False,
        "status": single_res["status"],
        "llm_judge": single_res["llm_judge"],
        "query": case["query"],
        "response_preview": single_res["response_preview"],
        "full_content": single_res["full_content"],
        "latency_ms": single_res["latency_ms"],
        "api_meta": single_res["api_meta"],
        "scores": single_res["scores"],
        "article_check": single_res["article_check"],
        "claim_check": single_res["claim_check"],
        "refusal_check": single_res["refusal_check"],
        "passed": single_res["passed"],
    }


# ---------------------------------------------------------------------------
# Runner Loop
# ---------------------------------------------------------------------------

async def run_benchmark(
    dataset_path: Path,
    category_filter: str | None,
    id_filter: str | None,
    dry_run: bool,
    concurrency: int,
    api_url: str,
    token: str,
    as_of_date: str,
    session_mode: bool,
    use_llm_judge: bool = False,
    llm_judge_model: str = "gemini-3.5-flash-lite",
) -> dict[str, Any]:
    data = json.loads(dataset_path.read_text(encoding="utf-8"))
    cases = data.get("test_cases", [])

    if category_filter:
        cases = [c for c in cases if c.get("category") == category_filter]
    if id_filter:
        cases = [c for c in cases if c.get("id") == id_filter]

    print(f"\n{'='*70}")
    print("  Tillegal AI - Golden IP Benchmark Runner (Option 1: API)")
    print(f"{'='*70}")
    print(f"  Dataset       : {dataset_path.name}")
    print(f"  Cases Count   : {len(cases)}")
    print(f"  Target API    : {api_url}")
    print(f"  As of date    : {as_of_date}")
    print(f"  Session Mode  : {session_mode} (Continuous history across queries)")
    print(f"  LLM Judge     : {use_llm_judge} ({llm_judge_model if use_llm_judge else 'disabled'})")
    print(f"  Dry run       : {dry_run}")
    print(f"  Started At    : {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    print(f"{'='*70}\n")

    results = []

    async with httpx.AsyncClient(timeout=300.0) as client:
        # Nếu bật session_mode trên tập câu hỏi đơn: chạy tuần tự và giữ history chung
        if session_mode:
            shared_session_history: list[dict[str, str]] = []
            for case in cases:
                res = await evaluate_case(
                    case=case,
                    client=client,
                    api_url=api_url,
                    token=token,
                    as_of_date=as_of_date,
                    dry_run=dry_run,
                    external_history=shared_session_history,
                    use_llm_judge=use_llm_judge,
                    llm_judge_model=llm_judge_model,
                )
                status = res["status"]
                composite = res["scores"]["composite"]
                score_str = f"{composite:.2f}" if composite is not None else "N/A"
                judge_info = f"  judge={res['scores']['llm_judge_overall']}/5" if res['scores'].get('llm_judge_overall') else ""
                print(f"  [{res['id']}] {status}  score={score_str}{judge_info}  latency={res['latency_ms']}ms  history_turns={len(shared_session_history)//2}")

                # Cập nhật lịch sử dùng chung
                if not res.get("is_multi_turn"):
                    shared_session_history.append({"role": "user", "content": case["query"]})
                    shared_session_history.append({"role": "assistant", "content": res.get("full_content", "")})
                results.append(res)
        else:
            # Chạy concurrent có kiểm soát với Semaphore
            sem = asyncio.Semaphore(concurrency)

            async def run_one(case):
                async with sem:
                    res = await evaluate_case(
                        case=case,
                        client=client,
                        api_url=api_url,
                        token=token,
                        as_of_date=as_of_date,
                        dry_run=dry_run,
                        use_llm_judge=use_llm_judge,
                        llm_judge_model=llm_judge_model,
                    )
                    status = res["status"]
                    composite = res["scores"]["composite"]
                    score_str = f"{composite:.2f}" if composite is not None else "N/A"
                    judge_info = f" judge={res['scores']['llm_judge_overall']}/5" if res['scores'].get('llm_judge_overall') else ""
                    info = f"turns={res['total_turns']}" if res.get("is_multi_turn") else f"latency={res['latency_ms']}ms"
                    print(f"  [{res['id']}] {status}  score={score_str}{judge_info}  {info}")
                    return res

            results = await asyncio.gather(*[run_one(c) for c in cases])

    # Tổng hợp chỉ số báo cáo
    total = len(results)
    passed = sum(1 for r in results if r["passed"])
    by_cat: dict[str, dict[str, Any]] = {}

    for r in results:
        cat = r["category"]
        if cat not in by_cat:
            by_cat[cat] = {"total": 0, "passed": 0, "scores": []}
        by_cat[cat]["total"] += 1
        if r["passed"]:
            by_cat[cat]["passed"] += 1
        s = r["scores"]["composite"]
        if s is not None:
            by_cat[cat]["scores"].append(s)

    category_summary = {}
    for cat, v in by_cat.items():
        avg = round(sum(v["scores"]) / len(v["scores"]), 3) if v["scores"] else None
        category_summary[cat] = {
            "passed": v["passed"],
            "total": v["total"],
            "pass_rate": round(v["passed"] / v["total"], 2) if v["total"] else 0,
            "avg_composite_score": avg,
        }

    scored = [r for r in results if not r["status"].endswith("_ERROR")]
    all_composites = [r["scores"]["composite"] for r in scored if r["scores"].get("composite") is not None]
    overall_avg = round(sum(all_composites) / len(all_composites), 3) if all_composites else None

    # Chỉ số trích dẫn nâng cao & LLM Judge
    turns = [turn for result in results for turn in result.get("turns", [result]) if not turn["status"].endswith("_ERROR")]
    all_precisions = [r["scores"]["citation_precision"] for r in turns if r["scores"].get("citation_precision") is not None]
    avg_precision = round(sum(all_precisions) / len(all_precisions), 3) if all_precisions else None

    all_clauses = [r["scores"]["clause_recall"] for r in turns if r["scores"].get("clause_recall") is not None]
    avg_clause_recall = round(sum(all_clauses) / len(all_clauses), 3) if all_clauses else None

    all_judge_scores = [r["scores"]["llm_judge_overall"] for r in turns if r["scores"].get("llm_judge_overall") is not None]
    avg_judge_score = round(sum(all_judge_scores) / len(all_judge_scores), 2) if all_judge_scores else None

    summary = {
        "run_at": datetime.now().isoformat(),
        "dataset": str(dataset_path),
        "scoring_version": 3,
        "scored_cases": len(scored),
        "quality_pass_rate": round(passed / len(scored), 3) if scored and not dry_run else None,
        "api_url": api_url,
        "as_of_date": as_of_date,
        "dry_run": dry_run,
        "session_mode": session_mode,
        "total_cases": total,
        "passed": passed,
        "failed": total - passed,
        "execution_errors": sum(r["status"].endswith("_ERROR") for r in results),
        "quality_failures": sum(r["status"] == "FAIL" for r in results),
        "pass_rate": round(passed / total, 3) if total else 0,
        "avg_composite_score": overall_avg,
        "avg_citation_precision": avg_precision,
        "avg_clause_recall": avg_clause_recall,
        "avg_llm_judge_score": avg_judge_score,
        "by_category": category_summary,
    }

    print(f"\n{'='*70}")
    print("  BENCHMARK SUMMARY")
    print(f"{'='*70}")
    print(f"  Pass rate               : {summary['pass_rate']:.1%}  ({passed}/{total})")
    print(f"  Avg composite score     : {overall_avg}")
    if avg_precision is not None:
        print(f"  Avg citation precision  : {avg_precision:.1%}")
    if avg_clause_recall is not None:
        print(f"  Avg clause recall       : {avg_clause_recall:.1%}")
    if avg_judge_score is not None:
        print(f"  Avg LLM Judge score     : {avg_judge_score} / 5.0")
    print("\n  By category:")
    for cat, v in category_summary.items():
        print(f"    {cat:<25} {v['pass_rate']:.0%}  ({v['passed']}/{v['total']})  avg={v['avg_composite_score']}")
    print(f"{'='*70}\n")

    return {"summary": summary, "results": list(results)}


# ---------------------------------------------------------------------------
# CLI Entry Point
# ---------------------------------------------------------------------------

def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    if hasattr(sys.stderr, "reconfigure"):
        sys.stderr.reconfigure(encoding="utf-8")

    parser = argparse.ArgumentParser(description="Tillegal AI - Golden IP Benchmark Runner (Option 1: Consultation API)")
    parser.add_argument("--dataset", type=Path, default=DEFAULT_DATASET, help="Đường dẫn file dataset JSON")
    parser.add_argument("--category", default=None, help="Lọc category")
    parser.add_argument("--id", dest="case_id", default=None, help="Chạy chỉ 1 case ID cụ thể")
    parser.add_argument("--api-url", default=DEFAULT_API_URL, help="URL của endpoint POST /consultation")
    parser.add_argument("--token", default=DEFAULT_TOKEN, help="X-AI-Service-Token để xác thực API")
    parser.add_argument("--as-of-date", default=DEFAULT_AS_OF_DATE, help="Ngày hiệu lực pháp luật (YYYY-MM-DD)")
    parser.add_argument("--session-mode", action="store_true", help="Bật chế độ giữ lịch sử liên tục qua các câu hỏi trong phiên")
    parser.add_argument("--dry-run", action="store_true", help="Chạy kiểm tra logic/schema giả lập, không gọi API thật")
    parser.add_argument("--concurrency", type=int, default=2, help="Số lượng request đồng thời (nếu không chạy session-mode)")
    parser.add_argument("--llm-judge", action="store_true", help="Bật LLM as a Judge để chấm điểm Semantic Quality (1-5)")
    parser.add_argument("--llm-judge-model", default="gemini-3.5-flash-lite", help="Tên model Gemini dùng làm Judge")
    parser.add_argument("--output", type=Path, default=None, help="Đường dẫn file JSON lưu kết quả")
    args = parser.parse_args()

    report = asyncio.run(
        run_benchmark(
            dataset_path=args.dataset,
            category_filter=args.category,
            id_filter=args.case_id,
            dry_run=args.dry_run,
            concurrency=args.concurrency,
            api_url=args.api_url,
            token=args.token,
            as_of_date=args.as_of_date,
            session_mode=args.session_mode,
            use_llm_judge=args.llm_judge,
            llm_judge_model=args.llm_judge_model,
        )
    )

    if args.output:
        out_path = args.output
    else:
        RESULTS_DIR.mkdir(parents=True, exist_ok=True)
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        suffix = "dry" if args.dry_run else "run"
        mode_suffix = "session" if args.session_mode else "cases"
        out_path = RESULTS_DIR / f"benchmark_ip_{mode_suffix}_{suffix}_{timestamp}.json"

    out_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"  Results saved → {out_path}\n")


if __name__ == "__main__":
    main()
