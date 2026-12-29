"""Human-readable detail lines for SSE status events.

Pure extraction from graph node state updates (deltas): no prompts, no LLM
calls. The stream loop in chat_service attaches the returned payload to the
"status" event under the "detail" key; clients that ignore the key stay
compatible.
"""

from __future__ import annotations

from dataclasses import is_dataclass, asdict
from typing import Any

MAX_LINES = 6
MAX_LINE_LENGTH = 140


def _as_mapping(value: Any) -> dict | None:
    """Accept plain dicts, pydantic models and dataclasses; reject the rest."""
    if isinstance(value, dict):
        return value
    if hasattr(value, "model_dump"):
        try:
            dumped = value.model_dump()
        except Exception:
            return None
        return dumped if isinstance(dumped, dict) else None
    if is_dataclass(value) and not isinstance(value, str):
        return asdict(value)
    return None


def _shorten(text: Any, limit: int = MAX_LINE_LENGTH) -> str | None:
    if not isinstance(text, str):
        return None
    cleaned = " ".join(text.split())
    if not cleaned:
        return None
    return cleaned if len(cleaned) <= limit else cleaned[: limit - 1].rstrip() + "…"


def _subquery_texts(plan_value: Any) -> list[str]:
    plan = _as_mapping(plan_value)
    if not plan:
        return []
    texts: list[str] = []
    for item in plan.get("subqueries") or []:
        item_map = _as_mapping(item)
        text = _shorten(item_map.get("text") if item_map else item, 120)
        if text:
            texts.append(text)
    return texts


def _query_lines(delta: dict) -> list[str]:
    lines: list[str] = []
    if _shorten(delta.get("clarification"), 160):
        lines.append("Cần làm rõ thêm thông tin trước khi tra cứu")
        return lines
    if delta.get("direct_reply"):
        lines.append("Câu hỏi ngoài phạm vi — trả lời trực tiếp")
        return lines
    subqueries = _subquery_texts(delta.get("plan") or delta.get("canonical_plan"))
    if subqueries:
        lines.append(f"Tách thành {len(subqueries)} ý tra cứu")
        lines.extend(f"• {text}" for text in subqueries[:4])
    return lines


def _search_lines(delta: dict) -> list[str]:
    result = _as_mapping(delta.get("search_result"))
    if not result:
        return []
    lines: list[str] = []
    if result.get("status") == "FAILED":
        lines.append("Tra cứu gặp lỗi — thử phục hồi")
        return lines
    responses = result.get("responses") or []
    matched = 0
    for response in responses:
        response_map = _as_mapping(response)
        if not response_map:
            continue
        query_text = _shorten(response_map.get("query"), 90) or "(truy vấn)"
        evidence = response_map.get("evidence") or []
        matched += len(evidence)
        docs: list[str] = []
        for item in evidence:
            item_map = _as_mapping(item)
            number = (item_map or {}).get("document_number") if item_map else getattr(item, "document_number", None)
            if number and number not in docs:
                docs.append(str(number))
        doc_note = f" ({', '.join(docs[:3])}{'…' if len(docs) > 3 else ''})" if docs else ""
        lines.append(f"“{query_text}” → {len(evidence)} căn cứ{doc_note}")
    if not lines:
        return ["Không tìm thấy căn cứ nào cho truy vấn này"]
    return lines


def _judge_lines(delta: dict, plan_value: Any) -> list[str]:
    carrier = _as_mapping(delta.get("judge_carrier"))
    result = _as_mapping((carrier or {}).get("judge_result")) if carrier else _as_mapping(delta.get("judge_result"))
    if not result:
        return []
    status = result.get("status")
    usable = result.get("usable_evidence_ids") or []
    lines: list[str] = []
    if status == "SUFFICIENT":
        lines.append(f"Đánh giá: đủ căn cứ trả lời ({len(usable)} evidence dùng được)")
    elif status == "INSUFFICIENT":
        lines.append("Đánh giá: chưa đủ căn cứ — cần tra cứu thêm")
    else:
        lines.append("Đánh giá gặp lỗi, thử phục hồi")
    plan = _as_mapping(plan_value) or {}
    issues = plan.get("issues") or []
    checks = result.get("issue_checks") or []
    coverage_label = {"full": "đủ", "partial": "một phần", "none": "chưa có"}
    for index, check in enumerate(checks[:4]):
        check_map = _as_mapping(check) or {}
        coverage = coverage_label.get(str(check_map.get("coverage")), str(check_map.get("coverage") or "?"))
        evidence_count = len(check_map.get("evidence_ids") or [])
        topic = _shorten(issues[index] if index < len(issues) else None, 80)
        lines.append(f"• Ý {index + 1}{f' ({topic})' if topic else ''}: {coverage} căn cứ — {evidence_count} evidence")
    for missing in (result.get("missing_items") or [])[:2]:
        text = _shorten(missing)
        if text:
            lines.append(f"Còn thiếu: {text}")
    return lines


def _refine_lines(delta: dict) -> list[str]:
    if delta.get("stop_reason") == "no_new_query" or delta.get("decision") == "summary":
        return ["Không tìm được truy vấn mới — chuyển sang soạn câu trả lời"]
    subqueries = _subquery_texts(delta.get("plan"))
    if subqueries:
        return [f"Truy vấn mới: “{text}”" for text in subqueries[:3]]
    return ["Tinh chỉnh truy vấn để tìm thêm căn cứ"]


def _summary_lines(delta: dict) -> list[str]:
    result = _as_mapping(delta.get("summary_result"))
    status = (result or {}).get("status")
    if status == "ABSTAINED_UNVERIFIED":
        return ["Chưa đủ căn cứ để kết luận — soạn trả lời thận trọng"]
    if status == "ERROR":
        return ["Soạn câu trả lời gặp lỗi"]
    return ["Bản nháp sẵn sàng — chuyển sang kiểm chứng"]


def _verify_lines(delta: dict) -> list[str]:
    report = _as_mapping(delta.get("verification_report"))
    if not report:
        return []
    run_status = report.get("run_status")
    if run_status == "SKIPPED":
        return ["Bản trả lời từ chối kết luận — không có nội dung để kiểm chứng"]
    claims = [c for c in (report.get("claim_reports") or []) if _as_mapping(c) is not None]
    supported = sum(1 for claim in claims if (_as_mapping(claim) or {}).get("content_supported") is True)
    unsupported = sum(1 for claim in claims if (_as_mapping(claim) or {}).get("content_supported") is False)
    if run_status == "COMPLETE" and unsupported == 0:
        lines = [f"Kiểm chứng: {supported}/{len(claims)} đoạn khớp nguồn"]
    else:
        lines = [f"Kiểm chứng: {supported} đoạn khớp, {unsupported} đoạn chưa hỗ trợ đầy đủ"]
    for claim in claims:
        claim_map = _as_mapping(claim) or {}
        if claim_map.get("content_supported") is False:
            text = _shorten(claim_map.get("claim_text") or claim_map.get("text"), 110)
            if text:
                lines.append(f"• Chưa khớp: {text}")
                break
    return lines


def _generic_lines(delta: dict) -> list[str]:
    lines: list[str] = []
    stop_reason = delta.get("stop_reason")
    if stop_reason == "no_new_query":
        lines.append("Không tìm được truy vấn mới — chuyển bước tiếp theo")
    errors = delta.get("errors") or []
    if errors:
        lines.append("Gặp lỗi: " + ", ".join(str(code) for code in errors[:3]))
    return lines


_EXTRACTORS = {
    "query": _query_lines,
    "search": _search_lines,
    "judge": _judge_lines,
    "refine": _refine_lines,
    "summary": _summary_lines,
    "verify": _verify_lines,
}


def build_stage_detail(node_name: str, delta: Any, plan: Any = None) -> dict | None:
    """Build the "detail" payload for a completed graph node.

    `plan` is the latest known query plan (from query/refine nodes) used to
    label judge issue checks with human-readable issue texts.
    """
    if not isinstance(delta, dict) or node_name in {"finalize", "accumulate"}:
        return None
    if node_name == "judge":
        lines = _judge_lines(delta, plan)
    elif node_name in _EXTRACTORS:
        lines = _EXTRACTORS[node_name](delta)
    elif node_name == "judge_retry":
        attempt = delta.get("judge_retries")
        lines = [f"Thử lại đánh giá căn cứ (lần {attempt})" if isinstance(attempt, int) else "Thử lại đánh giá căn cứ"]
    else:
        lines = _generic_lines(delta)
    lines = [line for line in lines if line][:MAX_LINES]
    if not lines:
        return None
    return {"lines": lines}
