"""Binding and per-request adapter for one Verify pass after final Summary."""

import asyncio
import json
import threading
from copy import copy, deepcopy
from dataclasses import asdict, replace
from time import perf_counter

from .adapter import bind_native, restore_carrier
from .contracts import VerificationReport
from .report_validation import validate_report_content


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
    technical = report["run_status"] in {"ERROR", "PARTIAL"}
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
    lines = ["Kết quả kiểm chứng", "• " + labels.get(report["overall_status"], "Chưa có kết luận kiểm chứng")]
    for index, claim in enumerate(report["claim_reports"], 1):
        lines.append(f"• Ý {index}: " + labels[claim["verification_status"]])
    if report["run_status"] in {"ERROR", "PARTIAL"}:
        lines.append("• Quá trình kiểm chứng gặp lỗi hoặc chưa hoàn tất.")
    if report.get("schema_version") == "verify-expanded-v1":
        lines.append("Đối chiếu hai phạm vi (không nâng nhãn citation gốc):")
        cited = {c["claim_id"]: c for c in report["claim_reports"]}
        for index, entry in enumerate(report["expanded_claim_reports"], 1):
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
    lines.append("• Báo cáo áp dụng cho các claim có cấu trúc; không xác nhận toàn bộ câu trả lời.")
    return "\n".join(lines)
