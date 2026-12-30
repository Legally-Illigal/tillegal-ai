"""Binding and per-request adapter for one Verify pass after final Summary."""

import asyncio
import json
import threading
from copy import copy, deepcopy
from dataclasses import asdict, replace
from time import perf_counter

from .adapter import bind_native, restore_carrier
from .contracts import VerificationReport
from .failure_display import failure_message
from .report_validation import validate_report_content

# Verify stops that mean "scope bounded", not "service broken": the draft stays
# usable and is completed with a partial-verification caveat.
SOFT_VERIFY_CODES = frozenset(
    {
        "VERIFY_BUDGET_EXHAUSTED",
        "VERIFY_EXPANSION_CALL_BUDGET",
        "VERIFY_DRAFT_DEADLINE",
        "VERIFY_EXPANSION_DEADLINE",
        # The context scan cap bounds a claim to its first max_citations citations;
        # the claim completes UNVERIFIED with a caveat instead of failing the run.
        "VERIFY_CITATION_SCAN_CAP",
        # Claim-scoped transient internal failures (agent.py, always carries claim_id):
        # the claim itself degrades to UNVERIFIED with the execution gate disclosed, so
        # a single provider hiccup must not void the whole completed draft.
        "VERIFY_INTERNAL_ERROR",
    }
)


def check_report(summary, carrier, report, *, context_pack=None, temporal_resolver=None, temporal_now=None):
    if report.get("schema_version") == "verify-temporal-v1":
        from .temporal_report import validate_temporal_report

        return validate_temporal_report(
            summary, carrier, report, resolver=temporal_resolver, now=temporal_now, context_pack=context_pack
        )
    if report.get("schema_version") == "verify-expanded-v1":
        from .expanded import validate_expanded_report

        return validate_expanded_report(summary, carrier, report, expected_context_pack=context_pack)
    if context_pack is not None:
        raise ValueError("VERIFY_CONTEXT_REPORT_VERSION_REQUIRED")
    parsed_report = VerificationReport.model_validate_json(json.dumps(report))
    bound = bind_native(summary, restore_carrier(carrier))
    if report["binding"] != bound.binding():
        raise ValueError("VERIFY_REPORT_BINDING_MISMATCH")
    validate_report_content(summary, parsed_report)
    return bound.binding()


async def verify_state(nodes, state):
    from src.applications.tillegal.graphs.multi_round import remaining_time

    remaining = remaining_time(state)
    interrupted = threading.Event()
    agent = copy(nodes.verify_agent)

    def cancel_check():
        if interrupted.is_set():
            raise TimeoutError("VERIFY_WORKFLOW_INTERRUPTED")

    agent.cancel_check = cancel_check
    agent.limits = replace(agent.limits, draft_timeout_seconds=min(agent.limits.draft_timeout_seconds, remaining))
    agent.context_builder = copy(agent.context_builder)
    agent.context_builder.limits = agent.limits
    if agent.context_builder.reader is not None:
        agent.context_builder.reader = copy(agent.context_builder.reader)
        if hasattr(agent.context_builder.reader, "audit"):
            agent.context_builder.reader.audit = []
        if hasattr(agent.context_builder.reader, "deadline_seconds"):
            agent.context_builder.reader.deadline_seconds = min(
                agent.context_builder.reader.deadline_seconds, remaining
            )
    summary, carrier = deepcopy(state["summary_result"]), deepcopy(state["judge_carrier"])
    payload = {"summary": summary, "carrier": asdict(carrier)}
    prepared = None
    if hasattr(agent, "prepare_context"):
        prepared = await asyncio.to_thread(agent.prepare_context, summary, carrier)
        remaining = remaining_time(state)
        agent.limits = replace(agent.limits, draft_timeout_seconds=min(agent.limits.draft_timeout_seconds, remaining))
        agent.context_builder.limits = agent.limits
        payload["context_pack"] = prepared.model_dump(mode="json")

    async def invoke():
        started = perf_counter()

        def run():
            bind_native(summary, carrier)
            report = (
                agent.verify(summary, carrier, context_pack=prepared)
                if prepared is not None
                else agent.verify(summary, carrier)
            )
            binding = check_report(summary, payload["carrier"], report, context_pack=prepared)
            return {
                "report": report,
                "binding": binding,
                "telemetry": {
                    **report["execution"],
                    "elapsed_seconds": perf_counter() - started,
                    "request_id": state["request_id"],
                    "run_id": state["run_id"],
                },
            }

        return await asyncio.to_thread(run)

    try:
        result, events = await nodes.run(state, "verify", invoke, payload)
    except BaseException:
        interrupted.set()
        raise
    report = result["report"]
    # Bounded-scope stops (budget/deadline) still leave a usable draft: complete the
    # run with verification_status=PARTIAL instead of failing it; per-claim caveats
    # already tell the user what was not checked. Anything else stays technical.
    soft_partial = report["run_status"] == "PARTIAL" and not (
        {e.get("code") for e in report.get("errors", [])} - SOFT_VERIFY_CODES
    )
    technical = report["run_status"] == "ERROR" or (report["run_status"] == "PARTIAL" and not soft_partial)
    return nodes.update(
        state,
        "verify",
        verification_report=report,
        verify_binding=result["binding"],
        verify_telemetry=result["telemetry"],
        events=events,
        status="ERROR" if technical else state.get("status"),
        **({"errors": ["VERIFY_" + report["run_status"]]} if technical else {}),
    )


def display_report(report):
    if report.get("schema_version") == "verify-temporal-v1":
        from .temporal_report import display_temporal

        projection = {k: v for k, v in report.items() if k not in {"base_report", "temporal_assessments"}}
        projection["schema_version"] = report["base_report"]["schema_version"]
        return display_report(projection) + "\n\n" + display_temporal(report)
    labels = {
        "VERIFIED": "Đã kiểm chứng",
        "INVALID": "Phát hiện lỗi kiểm chứng",
        "UNVERIFIED": "Chưa xác minh đầy đủ",
        "UNAVAILABLE": "Không truy cập được nguồn",
        "INSUFFICIENT_EVIDENCE": "Thiếu bằng chứng để kiểm chứng",
    }
    states = {
        "COMPLETE": "Đã hoàn tất lượt kiểm tra claim và trích dẫn.",
        "PARTIAL": "Lượt kiểm chứng mới hoàn tất một phần.",
        "ERROR": "Lượt kiểm chứng gặp lỗi, chưa thể hoàn tất.",
        "SKIPPED": "Không thực hiện kiểm chứng vì không có claim trong bản trả lời từ chối kết luận.",
    }
    lines = ["Kết quả kiểm chứng", "• " + states[report["run_status"]]]
    for index, claim in enumerate(report["claim_reports"], 1):
        support = claim.get("content_supported")
        detail = (
            "đoạn nguồn viện dẫn hỗ trợ nội dung."
            if support is True
            else "đoạn nguồn chưa hỗ trợ đầy đủ nội dung."
            if support is False
            else failure_message(claim) or "chưa đủ dữ liệu để đánh giá mức hỗ trợ của đoạn nguồn."
        )
        lines.append(f"• Ý {index}: " + detail)
        if claim["verification_status"] != "VERIFIED":
            lines.append("  Kết luận: " + labels[claim["verification_status"]] + ".")
    if report["run_status"] in {"ERROR", "PARTIAL"}:
        lines.append("• Quá trình kiểm chứng gặp lỗi hoặc chưa hoàn tất.")
    if report.get("schema_version") == "verify-expanded-v1":
        lines.append("Kiểm tra với ngữ cảnh bổ sung:")
        cited = {c["claim_id"]: c for c in report["claim_reports"]}
        for index, entry in enumerate(report["expanded_claim_reports"], 1):
            if entry["status"] == "NOT_EVALUATED":
                reason = {
                    "NO_ELIGIBLE_CONTEXT": "không có ngữ cảnh bổ sung đủ điều kiện.",
                    "RELATION_UNPROVEN": "chưa xác định được quan hệ nguồn của ngữ cảnh bổ sung.",
                    "CONTEXT_SELECTION_CAP": "ngữ cảnh bổ sung bị giới hạn bởi dung lượng cho phép.",
                }
                lines.append(
                    f"• Ý {index}: chưa thực hiện đánh giá mở rộng vì "
                    + reason.get(entry["reason_code"], "chưa đủ điều kiện thực hiện lượt kiểm tra này.")
                )
                continue
            original = cited[entry["claim_id"]]["content_supported"]
            left = (
                "có hỗ trợ" if original is True else "chưa hỗ trợ đầy đủ" if original is False else "chưa đánh giá đủ"
            )
            right = (
                "có hỗ trợ trong ngữ cảnh được cấp"
                if entry["content_supported"] is True
                else (
                    "chưa hỗ trợ đầy đủ" if entry["content_supported"] is False else "chưa đánh giá đủ/giới hạn context"
                )
            )
            lines.append(f"• Ý {index}: citation gốc {left}; khi đọc thêm context: {right}.")
    if any(e["code"] == "VERIFY_SOURCE_UNAVAILABLE" for e in report["errors"]) or any(
        c["verification_status"] == "UNAVAILABLE" for c in report["claim_reports"]
    ):
        lines.append(
            "• Không truy cập được nguồn; giữ nguyên trích dẫn, không tìm nguồn thay thế. "
            "Chưa thể xác nhận phần nội dung phụ thuộc nguồn này."
        )
    checks = {
        "citation_location": "vị trí trích dẫn",
        "source_authority": "thẩm quyền nguồn",
        "legal_version": "phiên bản văn bản",
        "temporal_validity": "hiệu lực theo thời điểm",
        "evidence_completeness": "độ đầy đủ ngữ cảnh",
    }
    unknown = [
        label
        for key, label in checks.items()
        if any(c["dimensions"][key]["outcome"] in {"UNKNOWN", "NOT_EVALUATED"} for c in report["claim_reports"])
    ]
    if unknown:
        lines.append("• Chưa xác minh đầy đủ: " + ", ".join(unknown) + ".")
    lines.append("• Báo cáo áp dụng cho các claim có cấu trúc; không xác nhận toàn bộ câu trả lời.")
    return "\n".join(lines)
