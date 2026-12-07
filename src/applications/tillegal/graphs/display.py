"""Final user projection; never mutate bound Summary or verification snapshots."""

import re
from copy import deepcopy

from src.applications.tillegal.agents.response.renderer import readable_limitations, source_location, source_url_line
from src.applications.tillegal.agents.verify.failure_display import failure_message


def verification_summary(report, *, temporal_enabled=None):
    """Compact public view; detailed dimensions/IDs remain in the bound report."""
    if temporal_enabled is None:
        temporal_enabled = report.get("schema_version") == "verify-temporal-v1"
    lines = ["Kết quả kiểm chứng"]
    state = report["run_status"]
    if state != "COMPLETE":
        message = {
            "PARTIAL": "Kiểm chứng mới hoàn tất một phần; kết quả còn giới hạn.",
            "ERROR": "Kiểm chứng gặp lỗi, chưa thể hoàn tất.",
            "SKIPPED": "Không thực hiện kiểm chứng vì không có nội dung khẳng định để kiểm tra.",
        }
        lines.append("• " + message[state])
    claims = report["claim_reports"]
    if claims and all(c.get("content_supported") is True for c in claims):
        lines.append("• Các đoạn nguồn viện dẫn hỗ trợ nội dung câu trả lời trong phạm vi đã kiểm tra.")
    else:
        for index, claim in enumerate(claims, 1):
            status = claim["verification_status"]
            support = claim.get("content_supported")
            detail = (
                "phát hiện lỗi kiểm chứng; chưa nên dựa vào nội dung này."
                if status == "INVALID"
                else "không truy cập được nguồn để xác nhận nội dung."
                if status == "UNAVAILABLE"
                else "đoạn nguồn hỗ trợ nội dung."
                if support is True
                else "đoạn nguồn chưa hỗ trợ đầy đủ nội dung."
                if support is False
                else failure_message(claim) or "chưa đủ dữ liệu để xác nhận mức hỗ trợ của nguồn."
            )
            lines.append(f"• Ý {index}: " + detail)
    # Never hide legal failures even when semantic content support is true.
    if claims and all(c.get("content_supported") is True for c in claims):
        for index, claim in enumerate(claims, 1):
            if claim["verification_status"] in {"INVALID", "UNAVAILABLE"}:
                lines.append(
                    f"• Ý {index}: "
                    + (
                        "phát hiện lỗi kiểm chứng."
                        if claim["verification_status"] == "INVALID"
                        else "không truy cập được nguồn."
                    )
                )
    base = report.get("base_report", report)
    for index, entry in enumerate(base.get("expanded_claim_reports", []), 1):
        if entry.get("content_supported") is True and claims[index - 1].get("content_supported") is not True:
            lines.append(f"• Ý {index}: có hỗ trợ khi đọc thêm ngữ cảnh; trích dẫn gốc vẫn chưa hỗ trợ đầy đủ.")
    # Default UNKNOWN source/version fields are internal limitations, not executed checks.
    # Only show temporal uncertainty here when temporal assessment is explicitly enabled.
    unresolved = [
        label
        for key, label in (
            ("temporal_validity", "hiệu lực"),
        )
        if (key != "temporal_validity" or temporal_enabled)
        and any(c["dimensions"][key]["outcome"] in {"UNKNOWN", "NOT_EVALUATED"} for c in claims)
    ]
    if unresolved:
        day = report.get("binding", {}).get("as_of_date")
        lines.append("• Chưa đủ dữ liệu xác nhận " + ", ".join(unresolved) + (" tại ngày " + day if day else "") + ".")
    if any(
        c["dimensions"][k]["outcome"] in {"UNKNOWN", "NOT_EVALUATED"}
        for c in claims
        for k in ("citation_location", "evidence_completeness")
    ):
        lines.append("• Việc kiểm tra giới hạn ở các đoạn nguồn được cung cấp, chưa xác nhận toàn bộ ngữ cảnh văn bản.")
    return "\n".join(lines)


def render_workflow_display(output, *, temporal_enabled=None):
    direct_reply = getattr(output, "direct_reply", None)
    if direct_reply:
        # Out-of-scope conversational input answered at the query stage itself;
        # no retrieval, judge, summary or verification artifacts follow.
        return direct_reply
    summary = output.summary_output
    if not summary:
        return (
            "Cần bổ sung thông tin: " + output.clarification
            if output.clarification
            else "Chưa thể tạo câu trả lời do lỗi xử lý."
        )
    if summary.get("status") == "ERROR":
        return "Chưa thể tạo câu trả lời do lỗi xử lý."
    report = output.verification_report
    if temporal_enabled is None:
        temporal_enabled = bool(report and report.get("schema_version") == "verify-temporal-v1")
    lines = []
    if output.judge_status == "INSUFFICIENT":
        lines.append("Chưa đủ căn cứ để trả lời đầy đủ câu hỏi. Phần có căn cứ hiện có được trình bày dưới đây.")
    if report and any(
        c["verification_status"] == "INVALID" or c.get("content_supported") is False for c in report["claim_reports"]
    ):
        lines.append("Lưu ý: bản nháp còn nội dung chưa được nguồn hỗ trợ đầy đủ hoặc có lỗi kiểm chứng.")
    lines += ["Câu trả lời", summary.get("answer_draft") or "Chưa có đủ căn cứ để tạo câu trả lời."]
    if any(c.get("source_metadata", {}).get("document_lookup_scope") for c in summary.get("citations", [])):
        lines.insert(
            0,
            "Phần trích văn bản được hỏi chỉ mô tả nội dung nguồn; "
            "chưa xác minh pháp lý và không phải kết luận nghĩa vụ hiện hành.",
        )
    if summary.get("citations"):
        lines += ["", "Nguồn tham khảo"]
        for citation in summary["citations"]:
            location = "; ".join(source_location(citation)) or "chưa xác định điều/khoản/điểm từ dữ liệu nguồn"
            lines.append(
                f"[{citation['citation_id']}] {citation.get('title') or 'Chưa xác định tên văn bản'} — {location}."
            )
            lines.append(source_url_line(citation))
    lines += [
        "",
        verification_summary(report, temporal_enabled=temporal_enabled)
        if report
        else "Kết quả kiểm chứng\n• Chưa thực hiện kiểm chứng claim và trích dẫn.",
    ]
    projection = deepcopy(summary)
    # Strip code-owned round tags before filtering technical-only limitations.
    projection["limitations"] = [re.sub(r"^ROUND:[^:]+:", "", x) for x in summary.get("limitations", [])]
    messages = readable_limitations(projection)
    raw = projection["limitations"]
    if temporal_enabled and not report and any("TEMPORAL" in x or "APPLICABILITY" in x for x in raw):
        messages.append("Chưa xác minh đầy đủ hiệu lực và khả năng áp dụng tại thời điểm yêu cầu.")
    if any("EXPERIMENTAL_ONLY" in x for x in raw):
        messages.append("Nguồn dữ liệu hiện được sử dụng trong phạm vi thử nghiệm.")
    if not report and any(
        x in raw for x in ("LEGAL_VERSION_AND_CONTEXT_NOT_VERIFIED", "NATIVE_CHUNK_NOT_VERIFIED_QUOTE")
    ):
        messages.append("Chưa xác minh độc lập đầy đủ vị trí trích dẫn, phiên bản và toàn bộ ngữ cảnh nguồn.")
    info = output.recovery_info
    if info:
        reasons = {
            "NO_NEW_ELIGIBLE_VERIFY_CONTEXT": "Không có ngữ cảnh bổ sung mới đủ điều kiện để kiểm chứng lại.",
            "EXPANDED_SUPPORT_CITATION_ATTRIBUTION_UNRESOLVED": (
                "Ngữ cảnh bổ sung hỗ trợ nội dung; trích dẫn gốc vẫn chưa hỗ trợ đầy đủ."
            ),
            "TOTAL_SEARCH_BUDGET": "Đã hết số lượt tìm kiếm cho phép; các phần chưa xác minh vẫn được giữ nguyên.",
            "POST_VERIFY_SEARCH_BUDGET": "Đã hết số lượt tìm bổ sung sau kiểm chứng.",
            "SOURCE_UNAVAILABLE_NO_REPLACEMENT": (
                "Không truy cập được nguồn; không tìm nguồn thay thế. Chưa thể xác nhận nội dung phụ thuộc nguồn này."
            ),
        }
        if info["stop_reason"] in reasons:
            messages.append(reasons[info["stop_reason"]])
    if messages:
        lines += ["", "Giới hạn", *["• " + x for x in dict.fromkeys(messages)]]
    if temporal_enabled and report and report.get("temporal_assessments"):
        from src.applications.tillegal.agents.verify.temporal_report import display_temporal

        lines += ["", display_temporal(report)]
        for assessment in report["temporal_assessments"]:
            reported = assessment.get("metadata", {}).get("reported_assessment", {})
            if reported:
                lines.append(
                    "Trạng thái nguồn báo cáo: "
                    + reported["source_reported_status"]
                    + "; tại ngày yêu cầu: "
                    + reported["status_at_requested_date"]
                    + " (metadata nguồn, chưa phải xác minh pháp lý độc lập)."
                )
    return "\n".join(lines)
