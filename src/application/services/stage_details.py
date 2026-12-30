"""Human-readable detail lines for SSE status events.

Pure extraction from graph node state updates (deltas): no prompts, no LLM
calls. The stream loop in chat_service attaches the returned payload to the
"status" event under the "detail" key; clients that ignore the key stay
compatible.

Payload shape:
- "lines": short headline strings (quick glance).
- "items": expandable sub-entries {"title", "body"} with the full underlying
  content (evidence chunk text, claim texts, judge gaps, verify assessments).
"""

from __future__ import annotations

import re
from dataclasses import asdict, is_dataclass
from typing import Any

MAX_LINES = 6
MAX_LINE_LENGTH = 140
# Mục con hiển thị FULL: không chặn số lượng hay độ dài body. Chỉ cắt title
# (dòng bấm) ở mức rất rộng để hàng không phá vỡ layout; nội dung luôn nguyên vẹn.
MAX_ITEM_TITLE_LENGTH = 300

# VN labels for verify semantic labels (agents/verify/contracts.py).
VERIFY_LABELS = {
    "SUPPORTED": "Khớp nguồn",
    "PARTIALLY_SUPPORTED": "Khớp một phần",
    "CONTRADICTED": "Mâu thuẫn nguồn",
    "NOT_SUPPORTED": "Không có căn cứ",
    "INSUFFICIENT_CONTEXT": "Thiếu ngữ cảnh",
}

# VN labels for per-claim verification status when no semantic assessment ran.
VERIFY_STATUS_LABELS = {
    "VERIFIED": "Đã kiểm chứng",
    "INVALID": "Vô hiệu",
    "UNVERIFIED": "Chưa kiểm chứng",
    "UNAVAILABLE": "Không khả dụng",
    "INSUFFICIENT_EVIDENCE": "Không đủ bằng chứng",
}

# VN labels for the 9 verification gates (agents/verify/contracts.py DIMENSIONS).
VERIFY_DIMENSION_LABELS = {
    "payload_integrity": "Toàn vẹn dữ liệu",
    "source_identity": "Danh tính nguồn",
    "citation_location": "Vị trí trích dẫn",
    "source_authority": "Thẩm quyền nguồn",
    "evidence_completeness": "Đầy đủ bằng chứng",
    "temporal_validity": "Hiệu lực thời điểm",
    "legal_version": "Phiên bản văn bản",
    "applicability": "Khả năng áp dụng",
    "execution": "Thực thi kiểm chứng",
}

VERIFY_OUTCOME_LABELS = {
    "FAIL": "không đạt",
    "UNKNOWN": "chưa chứng minh",
    "ERROR": "lỗi",
    "NOT_EVALUATED": "chưa đánh giá",
}

# VN labels for gate reason codes (context.py, temporal.py, semantic.py).
VERIFY_REASON_LABELS = {
    "NOT_INDEPENDENTLY_ESTABLISHED": "chưa được xác lập độc lập",
    "USER_FACTS_NOT_INDEPENDENTLY_VERIFIED": "thông tin do người dùng cung cấp chưa được kiểm chứng độc lập",
    "AUTHENTICITY_NOT_PROVEN_BY_URL_OR_UUID": "tính xác thực của nguồn chưa được chứng minh",
    "TEMPORAL_METADATA_NOT_COMPLETE_PROOF": "siêu dữ liệu thời gian chưa đủ làm bằng chứng hiệu lực",
    "LEGAL_VERSION_LINEAGE_UNAVAILABLE": "không truy được dòng phiên bản của văn bản",
    "LEGAL_CONTEXT_CLOSURE_UNPROVEN": "ngữ cảnh pháp lý trong đoạn trích không khép kín",
    "SEMANTIC_NOT_RUN": "chưa chạy bước đối chiếu ngữ nghĩa",
    "EFFECTIVE_FROM_UNKNOWN": "không xác định được ngày có hiệu lực",
    "EFFECTIVE_TO_NOT_CONFIRMED": "chưa xác nhận được ngày hết hiệu lực",
    "NO_HISTORICAL_STATUS_TIMELINE": "không có dòng thời gian trạng thái hiệu lực",
    "REPORTED_METADATA_ONLY": "chỉ có thông tin hiệu lực do nguồn tự khai báo",
    "CITATION_REPORTED_METADATA_CONFLICT": "siêu dữ liệu trích dẫn mâu thuẫn với nguồn",
    "TEMPORAL_METADATA_CONFLICT": "siêu dữ liệu thời gian mâu thuẫn nhau",
    "SOURCE_SNAPSHOT_CONFLICT": "các bản chụp nguồn mâu thuẫn nhau",
    "INVALID_DATE_METADATA": "siêu dữ liệu ngày tháng không hợp lệ",
    "INCONSISTENT_DATE_INTERVAL": "khoảng thời gian hiệu lực không nhất quán",
    "TEMPORAL_TIMELINE_NOT_COVERING_DATE": "dòng thời gian hiệu lực không phủ thời điểm tra cứu",
    "CITED_SOURCE_IDENTITY_DEFECT": "nguồn trích dẫn có khiếm khuyết định danh",
}

# VN labels for claim-level technical errors (agents/verify VerifyError codes).
VERIFY_ERROR_LABELS = {
    "VERIFY_SOURCE_UNAVAILABLE": "nguồn trích dẫn không khả dụng",
    "VERIFY_BUDGET_EXHAUSTED": "hết ngân sách kiểm chứng",
    "VERIFY_SKIPPED_AFTER_CONSECUTIVE_ERRORS": "bỏ qua sau chuỗi lỗi liên tiếp",
    "VERIFY_CITATION_SCAN_CAP": "vượt giới hạn số trích dẫn quét cho một đoạn",
    "VERIFY_EXPANSION_CALL_BUDGET": "hết ngân sách mở rộng ngữ cảnh",
    "VERIFY_EXPANSION_DEADLINE": "hết thời gian mở rộng ngữ cảnh",
    "VERIFY_EXPANSION_TIMEOUT": "quá thời gian mở rộng ngữ cảnh",
    "VERIFY_INVALID_SEMANTIC_OUTPUT": "kết quả đối chiếu ngữ nghĩa không hợp lệ",
    "VERIFY_SEMANTIC_SHAPE": "kết quả đối chiếu ngữ nghĩa sai định dạng",
    "VERIFY_DATABASE_TIMEOUT": "truy vấn dữ liệu quá thời gian chờ",
}

# VN labels for recovery node decisions and stop reasons (graphs/recovery.py,
# agents/verify/recovery_policy.py).
RECOVERY_DECISION_LABELS = {
    "post_verify_search": "Tiếp tục phục hồi: tra cứu bổ sung căn cứ",
    "search_more": "Tiếp tục phục hồi: tra cứu bổ sung căn cứ",
    "revise_draft": "Tiếp tục phục hồi: viết lại đoạn chưa khớp nguồn",
    "verify_retry": "Tiếp tục phục hồi: kiểm chứng lại",
    # Decision set by revise_draft/post_verify_search when the repair step
    # succeeded and the graph routes back to the verify node.
    "verify": "Bước phục hồi hoàn tất — chạy lại kiểm chứng với dữ liệu mới",
}

RECOVERY_STOP_LABELS = {
    "NO_SUPPORTED_RECOVERY_ACTION": (
        "Không còn biện pháp phục hồi phù hợp: nội dung đã khớp nguồn, chỉ thiếu chứng cứ "
        "pháp lý khép kín — tra cứu thêm không tạo ra chứng cứ tốt hơn và viết lại bản nháp "
        "không sửa được gì, nên hệ thống hoàn tất trả lời kèm lưu rõ từng đoạn chưa kiểm chứng."
    ),
    "USER_FACTS_OR_APPLICABILITY_UNKNOWN": (
        "Còn thông tin do bạn cung cấp chưa được kiểm chứng độc lập — hệ thống không tự suy diễn "
        "giúp; bổ sung tài liệu gốc để phần đó được kiểm chứng."
    ),
    "TEMPORAL_INVALID_AT_AS_OF_DATE": (
        "Văn bản trích dẫn không còn hiệu lực tại thời điểm tra cứu — không thể khắc phục bằng "
        "nội dung khác nên phục hồi dừng tại đây."
    ),
    "VERIFY_SOURCE_UNAVAILABLE": (
        "Nguồn trích dẫn không lấy được từ kho lưu trữ — chính sách không tiêu ngân sách phục hồi "
        "cho nguồn đã xác định là không khả dụng."
    ),
    "RECOVERY_STEP_BUDGET": "Đã dùng hết số bước phục hồi cho phép.",
    "TOTAL_SEARCH_BUDGET": "Đã dùng hết ngân sách tra cứu của phiên.",
    "POST_VERIFY_SEARCH_BUDGET": "Đã dùng hết ngân sách tra cứu sau kiểm chứng.",
    "VERIFY_RETRY_BUDGET": "Đã dùng hết số lần kiểm chứng lại cho phép.",
    "DRAFT_REVISION_BUDGET": "Đã dùng hết số lần viết lại bản nháp cho phép.",
    "NO_NEW_RECOVERY_QUERY": "Không tạo được truy vấn mới hữu ích để tra cứu thêm.",
    "NO_NEW_RECOVERY_CONTEXT": "Tra cứu bổ sung không trả về ngữ cảnh mới.",
    "NO_NEW_ELIGIBLE_VERIFY_CONTEXT": "Không còn ngữ cảnh đủ điều kiện để kiểm chứng lại.",
    "RECOVERY_JUDGE_ERROR": "Bước đánh giá trong phục hồi gặp lỗi kỹ thuật.",
    "VERIFY_SEARCH_PLANNER_UNAVAILABLE": "Bộ lập kế hoạch tra cứu không khả dụng.",
}

# VN labels for retrieval score kinds (UnifiedEvidence.score_kind).
SCORE_KIND_LABELS = {
    "BM25": "BM25",
    "COSINE_SIMILARITY": "tương đồng",
    "RRF": "RRF",
    "EXACT_MATCH": "khớp chính xác",
    "DOCUMENT_IDENTITY": "định danh VB",
}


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


def _full(text: Any) -> str | None:
    """Return the original text in full (line breaks included)."""
    if not isinstance(text, str):
        return None
    cleaned = text.strip()
    return cleaned or None


def _item(title: Any, body: Any) -> dict | None:
    title_text = _shorten(title, MAX_ITEM_TITLE_LENGTH)
    body_text = _full(body)
    if not title_text or not body_text:
        return None
    return {"title": title_text, "body": body_text}


_LOCATION_LABELS = {"article": "Điều", "clause": "Khoản", "point": "Điểm", "paragraph": "Đoạn"}
_LOCATION_KEYWORDS = set(_LOCATION_LABELS) | {"chapter", "section", "appendix", "annex", "table", "part"}


def _humanize_location(location: Any) -> str | None:
    """Turn node/block slugs like "chapter-v-article-70-clause-1" into "Điều 70, Khoản 1"."""
    if not isinstance(location, str) or not location.strip():
        return None
    tokens = location.strip().lower().split("-")
    parts: list[str] = []
    index = 0
    while index < len(tokens):
        token = tokens[index]
        if token in _LOCATION_LABELS:
            values: list[str] = []
            scan = index + 1
            while scan < len(tokens) and tokens[scan] not in _LOCATION_KEYWORDS:
                values.append(tokens[scan])
                scan += 1
            if values:
                value = "-".join(values)
                if len(value) <= 10:
                    parts.append(f"{_LOCATION_LABELS[token]} {value}")
                index = scan
                continue
        index += 1
    return ", ".join(parts) if parts else None


def _short_document_name(value: Any, limit: int = 48) -> str | None:
    """Strip the issuing-authority suffix ("... của Bộ X") then shorten."""
    if not isinstance(value, str):
        return None
    cleaned = value.strip()
    if not cleaned:
        return None
    cleaned = re.split(r"\s+của\s+", cleaned, maxsplit=1)[0].strip()
    return _shorten(cleaned, limit)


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


def _subquery_full_texts(plan_value: Any) -> list[str]:
    plan = _as_mapping(plan_value)
    if not plan:
        return []
    texts: list[str] = []
    for item in plan.get("subqueries") or []:
        item_map = _as_mapping(item)
        text = _full(item_map.get("text") if item_map else item)
        if text:
            texts.append(text)
    return texts


def _query_detail(delta: dict) -> tuple[list[str], list[dict]]:
    lines: list[str] = []
    if _shorten(delta.get("clarification"), 160):
        lines.append("Cần làm rõ thêm thông tin trước khi tra cứu")
        return lines, []
    if delta.get("direct_reply"):
        lines.append("Câu hỏi ngoài phạm vi — trả lời trực tiếp")
        return lines, []
    plan_value = delta.get("plan") or delta.get("canonical_plan")
    subqueries = _subquery_texts(plan_value)
    items: list[dict] = []
    if subqueries:
        lines.append(f"Tách thành {len(subqueries)} ý tra cứu")
        lines.extend(f"• {text}" for text in subqueries[:4])
        # Dòng lines đã hiện đủ text ngắn: chỉ thêm mục con khi text bị cắt.
        for index, text in enumerate(_subquery_full_texts(plan_value)):
            if len(text) <= 120:
                continue
            entry = _item(f"Ý tra cứu {index + 1}", text)
            if entry:
                items.append(entry)
    return lines, items


def _search_detail(delta: dict) -> tuple[list[str], list[dict]]:
    result = _as_mapping(delta.get("search_result"))
    if not result:
        return [], []
    lines: list[str] = []
    if result.get("status") == "FAILED":
        lines.append("Tra cứu gặp lỗi — thử phục hồi")
        return lines, []
    responses = [r for r in (result.get("responses") or []) if _as_mapping(r) is not None]
    matched = 0
    for response in responses:
        response_map = _as_mapping(response) or {}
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
        return ["Không tìm thấy căn cứ nào cho truy vấn này"], []

    items: list[dict] = []
    seen_chunks: set[str] = set()
    # Round-robin across responses so each subquery keeps its best ranks visible.
    evidence_rows = [(r.get("evidence") or [], i) for i, r in enumerate(_as_mapping(x) or {} for x in responses)]
    multi_response = len(evidence_rows) > 1
    max_len = max((len(rows) for rows, _ in evidence_rows), default=0)
    for rank in range(max_len):
        for rows, response_index in evidence_rows:
            if rank >= len(rows):
                continue
            entry = _evidence_item(rows[rank], response_index, multi_response)
            if entry is None:
                continue
            key = str(entry.get("chunk_key") or "")
            if key and key in seen_chunks:
                continue
            if key:
                seen_chunks.add(key)
            items.append(entry)
    return lines, items


def _evidence_item(evidence: Any, response_index: int, multi_response: bool) -> dict | None:
    ev = _as_mapping(evidence)
    if not ev:
        return None
    content = _full(ev.get("content"))
    if not content:
        return None
    parts: list[str] = []
    if multi_response:
        parts.append(f"Ý {response_index + 1}")
    location = _humanize_location(ev.get("node_id") or ev.get("block_id"))
    if location:
        parts.append(location)
    document = _short_document_name(ev.get("document_number") or ev.get("title"))
    if document:
        parts.append(document)
    score_kind = SCORE_KIND_LABELS.get(str(ev.get("score_kind") or ""), str(ev.get("score_kind") or ""))
    score = ev.get("raw_score")
    if isinstance(score, (int, float)):
        parts.append(f"{score_kind} {float(score):.2f}")
    if not parts:
        parts.append("Căn cứ")
    title = " · ".join(parts)
    entry = _item(title, content)
    if entry is not None and ev.get("chunk_key"):
        entry["chunk_key"] = str(ev["chunk_key"])
    return entry


def _judge_result(delta: dict) -> dict | None:
    carrier = _as_mapping(delta.get("judge_carrier"))
    return _as_mapping((carrier or {}).get("judge_result")) if carrier else _as_mapping(delta.get("judge_result"))


def _judge_detail(delta: dict, plan_value: Any) -> tuple[list[str], list[dict]]:
    result = _judge_result(delta)
    if not result:
        return [], []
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

    # missing_items chỉ nằm ở mục con (đầy đủ) để không trùng nội dung.
    items: list[dict] = []
    for missing in (result.get("missing_items") or [])[:4]:
        entry = _item(f"Còn thiếu: {_shorten(missing, 100)}", missing)
        if entry:
            items.append(entry)
    return lines, items


def _refine_detail(delta: dict) -> tuple[list[str], list[dict]]:
    if delta.get("stop_reason") == "no_new_query" or delta.get("decision") == "summary":
        return ["Không tìm được truy vấn mới — chuyển sang soạn câu trả lời"], []
    subqueries = _subquery_texts(delta.get("plan"))
    if subqueries:
        lines = [f"Truy vấn mới: “{text}”" for text in subqueries[:3]]
        items = [
            entry
            for index, text in enumerate(_subquery_full_texts(delta.get("plan")))
            if len(text) > 120 and (entry := _item(f"Truy vấn mới {index + 1}", text)) is not None
        ]
        return lines, items
    return ["Tinh chỉnh truy vấn để tìm thêm căn cứ"], []


def _summary_detail(delta: dict) -> tuple[list[str], list[dict]]:
    result = _as_mapping(delta.get("summary_result"))
    status = (result or {}).get("status")
    if status == "ABSTAINED_UNVERIFIED":
        return ["Chưa đủ căn cứ để kết luận — soạn trả lời thận trọng"], []
    if status == "ERROR":
        return ["Soạn câu trả lời gặp lỗi"], []
    return ["Bản nháp sẵn sàng — chuyển sang kiểm chứng"], []


def _claim_text(claim_map: dict) -> str | None:
    return (
        claim_map.get("original_text")
        or claim_map.get("claim_text")
        or claim_map.get("text")
    )


def _append_semantic(body_parts: list[str], semantic: dict, prefix: str) -> None:
    """Append explanation + supporting quotes from one semantic assessment."""
    label = VERIFY_LABELS.get(str(semantic.get("label")), str(semantic.get("label") or "?"))
    explanation = _full(semantic.get("explanation"))
    if explanation:
        body_parts.append(f"{prefix} [{label}]: {explanation}")
    for quote in (semantic.get("quotes") or [])[:2]:
        quote_map = _as_mapping(quote) or {}
        quote_text = _full(quote_map.get("quote"))
        if not quote_text:
            continue
        resolution = str(quote_map.get("resolution") or "")
        note = "" if resolution == "RESOLVED" else f" ({resolution or 'chưa đối chiếu'})"
        body_parts.append(f"Trích nguồn{note}: “{quote_text}”")
    missing_conditions = [str(c) for c in (semantic.get("missing_conditions") or []) if str(c).strip()]
    if missing_conditions:
        body_parts.append("Điều kiện còn thiếu: " + "; ".join(missing_conditions[:4]))


def _unproven_reasons(claim_map: dict) -> list[str]:
    """List the unmet legal gates and technical errors that block a VERIFIED verdict."""
    reasons: list[str] = []
    dimensions = _as_mapping(claim_map.get("dimensions")) or {}
    for key, check in dimensions.items():
        check_map = _as_mapping(check) or {}
        outcome = str(check_map.get("outcome") or "")
        if outcome in {"PASS", "NOT_APPLICABLE"}:
            continue
        gate = VERIFY_DIMENSION_LABELS.get(str(key), str(key))
        outcome_vn = VERIFY_OUTCOME_LABELS.get(outcome, outcome.lower())
        codes = [str(code) for code in (check_map.get("reason_codes") or []) if str(code).strip()]
        detail = "; ".join(VERIFY_REASON_LABELS.get(code, code) for code in codes) if codes else "không nêu mã lý do"
        reasons.append(f"• Cổng {gate} ({outcome_vn}): {detail}")
    error_codes = [
        str((_as_mapping(error) or {}).get("code") or "")
        for error in (claim_map.get("errors") or [])
        if _as_mapping(error) is not None
    ]
    error_codes = [code for code in error_codes if code]
    if error_codes:
        reasons.append(
            "• Lỗi kỹ thuật: " + "; ".join(VERIFY_ERROR_LABELS.get(code, code) for code in error_codes[:3])
        )
    return reasons


def _unrecovered_note(claim_map: dict) -> str | None:
    """Explain why this claim is left as-is instead of being repaired further."""
    status = str(claim_map.get("verification_status") or "")
    if status == "VERIFIED":
        return None
    error_codes = {
        str((_as_mapping(error) or {}).get("code") or "")
        for error in (claim_map.get("errors") or [])
        if _as_mapping(error) is not None
    }
    dimensions = _as_mapping(claim_map.get("dimensions")) or {}

    def gate_codes(key: str) -> set[str]:
        check = _as_mapping(dimensions.get(key) or {}) or {}
        return {str(code) for code in (check.get("reason_codes") or [])}

    if status == "UNAVAILABLE" or "VERIFY_SOURCE_UNAVAILABLE" in error_codes:
        return (
            "Nguồn trích dẫn không lấy được từ kho lưu trữ — chính sách không tiêu ngân sách "
            "phục hồi cho nguồn đã xác định là không khả dụng."
        )
    if status == "INVALID":
        return (
            "Trích dẫn bị bác bỏ ở cổng cứng (vị trí/phiên bản/hiệu lực sai) — nội dung khác "
            "không khắc phục được lỗi định danh nên không phục hồi thêm."
        )
    if "VERIFY_SKIPPED_AFTER_CONSECUTIVE_ERRORS" in error_codes:
        return (
            "Đoạn chưa được đánh giá do Verify dừng sau chuỗi lỗi liên tiếp — kết quả thử lại "
            "(nếu còn ngân sách) sẽ hiện ở bước Khôi phục sau kiểm chứng."
        )
    if "USER_FACTS_NOT_INDEPENDENTLY_VERIFIED" in gate_codes("applicability"):
        return (
            "Còn vế dựa trên thông tin do bạn cung cấp, chưa kiểm chứng độc lập được — hệ thống "
            "không tự xác nhận; bổ sung tài liệu gốc để phần đó được kiểm chứng."
        )
    if status == "INSUFFICIENT_EVIDENCE":
        return (
            "Thiếu thông tin có thể tìm thêm được — dạng này thuộc phạm vi phục hồi bằng tra cứu "
            "bổ sung; kết quả xem ở bước Khôi phục sau kiểm chứng."
        )
    if claim_map.get("content_supported") is True:
        return (
            "Nội dung khớp nguồn về ngữ nghĩa nhưng các cổng pháp lý nêu trên chưa chứng minh trọn: "
            "tra cứu thêm không tạo ra chứng cứ khép kín hơn cho dạng này và viết lại bản nháp "
            "không sửa được gì — hệ thống dừng phục hồi và lưu rõ trạng thái thay vì tự suy diễn."
        )
    return None


def _best_semantic_label(claim_map: dict) -> str | None:
    """Strongest semantic label across pairs, for single-citation claims (no joint)."""
    rank = {
        "SUPPORTED": 4,
        "PARTIALLY_SUPPORTED": 3,
        "INSUFFICIENT_CONTEXT": 2,
        "NOT_SUPPORTED": 1,
        "CONTRADICTED": 0,
    }
    best: tuple[int, str] | None = None
    for pair in (claim_map.get("pairs") or {}).values():
        pair_map = _as_mapping(pair) or {}
        semantic = _as_mapping(pair_map.get("semantic")) or {}
        label = str(semantic.get("label") or "")
        if label in rank and (best is None or rank[label] > best[0]):
            best = (rank[label], label)
    return VERIFY_LABELS.get(best[1]) if best else None


def _verify_detail(delta: dict) -> tuple[list[str], list[dict]]:
    report = _as_mapping(delta.get("verification_report"))
    if not report:
        return [], []
    run_status = report.get("run_status")
    if run_status == "SKIPPED":
        return ["Bản trả lời từ chối kết luận — không có nội dung để kiểm chứng"], []
    claims = [c for c in (report.get("claim_reports") or []) if _as_mapping(c) is not None]

    def _claim_label(claim_map: dict) -> str:
        joint = _as_mapping(claim_map.get("joint")) or {}
        content_supported = claim_map.get("content_supported")
        return (
            VERIFY_LABELS.get(str(joint.get("label")))
            or _best_semantic_label(claim_map)
            or ("Khớp nguồn" if content_supported is True else None)
            or ("Không có căn cứ" if content_supported is False else None)
            or VERIFY_STATUS_LABELS.get(
                str(claim_map.get("verification_status")), str(claim_map.get("verification_status") or "?")
            )
        )

    # Dòng tổng đếm theo đúng nhãn hiển thị của từng mục để không bao giờ
    # lệch danh sách (claim content_supported=None trước đây bị rơi khỏi count).
    label_counts: dict[str, int] = {}
    for claim in claims:
        label = _claim_label(_as_mapping(claim) or {})
        label_counts[label] = label_counts.get(label, 0) + 1
    count_order = [
        "Khớp nguồn",
        "Khớp một phần",
        "Không có căn cứ",
        "Thiếu ngữ cảnh",
        "Chưa kiểm chứng",
    ]
    ordered = [label for label in count_order if label_counts.get(label)]
    ordered += [label for label in label_counts if label not in count_order]
    supported = label_counts.get("Khớp nguồn", 0)
    if run_status == "COMPLETE" and len(ordered) == 1 and ordered[0] == "Khớp nguồn":
        lines = [f"Kiểm chứng: {supported}/{len(claims)} đoạn khớp nguồn"]
    else:
        phrase = {"Khớp nguồn": "khớp nguồn", "Khớp một phần": "khớp một phần",
                  "Không có căn cứ": "không có căn cứ", "Thiếu ngữ cảnh": "thiếu ngữ cảnh",
                  "Chưa kiểm chứng": "chưa kiểm chứng"}
        segments = [f"{label_counts[label]} đoạn {phrase.get(label, label.lower())}" for label in ordered]
        lines = ["Kiểm chứng: " + ", ".join(segments)]
    for claim in claims:
        claim_map = _as_mapping(claim) or {}
        if claim_map.get("content_supported") is False:
            text = _shorten(_claim_text(claim_map), 110)
            if text:
                lines.append(f"• Chưa hỗ trợ trọn vẹn: {text}")
                break

    items: list[dict] = []
    for index, claim in enumerate(claims):
        claim_map = _as_mapping(claim) or {}
        claim_body = _full(_claim_text(claim_map))
        if not claim_body:
            continue
        label = _claim_label(claim_map)
        entry = _item(f"Đoạn {index + 1} — {label}", claim_body)
        if entry is None:
            continue
        joint = _as_mapping(claim_map.get("joint")) or {}
        body_parts = [f"Đoạn trong bản nháp: {claim_body}"]
        if joint:
            _append_semantic(body_parts, joint, "Nhận định")
        else:
            # Claim một trích dẫn: đánh giá ngữ nghĩa nằm trong pairs, không có joint.
            for citation_id, pair in (claim_map.get("pairs") or {}).items():
                pair_map = _as_mapping(pair) or {}
                semantic = _as_mapping(pair_map.get("semantic"))
                if semantic:
                    _append_semantic(body_parts, semantic, f"Trích dẫn {citation_id}")
        status_vn = VERIFY_STATUS_LABELS.get(
            str(claim_map.get("verification_status")), str(claim_map.get("verification_status") or "?")
        )
        body_parts.append(f"Trạng thái kiểm định: {status_vn}")
        if str(claim_map.get("verification_status") or "") != "VERIFIED":
            reasons = _unproven_reasons(claim_map)
            if reasons:
                body_parts.append("Lý do chưa kiểm chứng:\n" + "\n".join(reasons))
            note = _unrecovered_note(claim_map)
            if note:
                body_parts.append("Vì sao dừng ở đây: " + note)
        entry["body"] = "\n\n".join(body_parts)
        items.append(entry)
    return lines, items


# Stop reasons that fire only AFTER the recovery search has run: the delta's
# "plan" is the recovery plan (new queries actually searched), not the original.
_POST_SEARCH_STOPS = {"NO_NEW_RECOVERY_CONTEXT", "NO_NEW_ELIGIBLE_VERIFY_CONTEXT"}


def _recover_detail(delta: dict) -> tuple[list[str], list[dict]]:
    stop = delta.get("recovery_stop")
    decision = delta.get("recovery_decision")
    if isinstance(stop, str) and stop.strip():
        label = RECOVERY_STOP_LABELS.get(stop, stop)
        lines: list[str] = []
        if stop in _POST_SEARCH_STOPS:
            queries = _subquery_texts(delta.get("plan"))
            if queries:
                shown = "; ".join(f"«{q}»" for q in queries[:3])
                extra = f" (+{len(queries) - 3} truy vấn khác)" if len(queries) > 3 else ""
                lines.append(f"Đã tra cứu thêm với {len(queries)} truy vấn mới: {shown}{extra}")
        lines.append(f"Khôi phục dừng: {label}")
        return lines, []
    if isinstance(decision, str) and decision in RECOVERY_DECISION_LABELS:
        return [RECOVERY_DECISION_LABELS[decision]], []
    return [], []


def _generic_detail(delta: dict) -> tuple[list[str], list[dict]]:
    lines: list[str] = []
    stop_reason = delta.get("stop_reason")
    if stop_reason == "no_new_query":
        lines.append("Không tìm được truy vấn mới — chuyển bước tiếp theo")
    errors = delta.get("errors") or []
    if errors:
        lines.append("Gặp lỗi: " + ", ".join(str(code) for code in errors[:3]))
    return lines, []


_EXTRACTORS = {
    "query": _query_detail,
    "search": _search_detail,
    "judge": _judge_detail,
    "refine": _refine_detail,
    "summary": _summary_detail,
    "verify": _verify_detail,
    # Recovery nodes: stop() can fire from inside any of them (not only
    # "recover"), so each must surface recovery_stop/recovery_decision.
    "recover": _recover_detail,
    "recovery_stop": _recover_detail,
    "post_verify_search": _recover_detail,
    "revise_draft": _recover_detail,
    "verify_retry": _recover_detail,
}


def _clean_items(items: list[dict]) -> list[dict]:
    cleaned: list[dict] = []
    for item in items:
        if not item or not item.get("title") or not item.get("body"):
            continue
        cleaned.append({key: value for key, value in item.items() if key in ("title", "body")})
    return cleaned


def build_stage_detail(node_name: str, delta: Any, plan: Any = None) -> dict | None:
    """Build the "detail" payload for a completed graph node.

    `plan` is the latest known query plan (from query/refine nodes) used to
    label judge issue checks with human-readable issue texts.
    """
    if not isinstance(delta, dict) or node_name in {"finalize", "accumulate"}:
        return None
    if node_name == "judge":
        lines, items = _judge_detail(delta, plan)
    elif node_name == "judge_retry":
        attempt = delta.get("judge_retries")
        lines = [f"Thử lại đánh giá căn cứ (lần {attempt})" if isinstance(attempt, int) else "Thử lại đánh giá căn cứ"]
        items = []
    elif node_name in _EXTRACTORS:
        lines, items = _EXTRACTORS[node_name](delta)
    else:
        lines, items = _generic_detail(delta)
    lines = [line for line in lines if line][:MAX_LINES]
    items = _clean_items(items)
    if not lines and not items:
        return None
    payload: dict[str, object] = {"lines": lines}
    if items:
        payload["items"] = items
    return payload
