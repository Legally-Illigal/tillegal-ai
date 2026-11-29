"""Binding and per-request adapter for one Verify pass after final Summary."""

import asyncio
import json
import threading
from copy import copy, deepcopy
from dataclasses import asdict, replace
from time import perf_counter

from .adapter import bind_native, restore_carrier
from .contracts import VerificationReport


def check_report(summary, carrier, report):
    VerificationReport.model_validate_json(json.dumps(report))
    bound = bind_native(summary, restore_carrier(carrier))
    if report["binding"] != bound.binding():
        raise ValueError("VERIFY_REPORT_BINDING_MISMATCH")
    if report["run_status"] not in {"ERROR", "SKIPPED"} and (
        [c["claim_id"] for c in summary["claims"]] != [c["claim_id"] for c in report["claim_reports"]]
    ):
        raise ValueError("VERIFY_REPORT_CLAIMS_MISMATCH")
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

    async def invoke():
        started = perf_counter()

        def run():
            bound = bind_native(summary, carrier)
            report = agent.verify(summary, carrier)
            check_report(summary, payload["carrier"], report)
            return {
                "report": report,
                "binding": bound.binding(),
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
    lines.append("• Báo cáo áp dụng cho các claim có cấu trúc; không xác nhận toàn bộ câu trả lời.")
    return "\n".join(lines)
