"""Final projection reflects verification without mutating bound snapshots."""

from copy import deepcopy
from types import SimpleNamespace

from src.applications.tillegal.graphs.display import render_workflow_display


def test_final_projection_keeps_answer_and_binding_inputs():
    summary = {
        "status": "DRAFT_UNVERIFIED",
        "answer_draft": "Nội dung nguyên bản. [R1]",
        "citations": [],
        "limitations": ["ROUND:round-1:TEMPORAL_METADATA_INCOMPLETE", "Thiếu tên cơ quan."],
    }
    report = {"run_status": "COMPLETE", "overall_status": "UNVERIFIED", "claim_reports": [], "errors": []}
    output = SimpleNamespace(
        summary_output=summary, verification_report=report, judge_status="INSUFFICIENT", recovery_info=None
    )
    before = deepcopy((summary, report))
    text = render_workflow_display(output)
    assert "Kết quả kiểm chứng" in text
    assert "Nội dung nguyên bản. [R1]" in text
    assert "Thiếu tên cơ quan." in text
    assert text.startswith("Câu trả lời\n" + summary["answer_draft"])
    assert "Chưa đủ căn cứ để trả lời đầy đủ" not in text
    assert "ROUND:" not in text and "TEMPORAL_METADATA" not in text
    assert "chưa được kiểm chứng claim" not in text
    assert (summary, report) == before


def test_disabled_verify_is_explicit():
    output = SimpleNamespace(
        summary_output={"answer_draft": "Draft.", "limitations": []},
        verification_report=None,
        judge_status="SUFFICIENT",
        recovery_info=None,
    )
    assert "Chưa thực hiện kiểm chứng" in render_workflow_display(output)


def test_expanded_not_evaluated_is_not_verify_not_run():
    from src.applications.tillegal.agents.verify.integration import display_report

    claim = {
        "claim_id": "C1",
        "content_supported": True,
        "verification_status": "UNVERIFIED",
        "dimensions": {
            k: {"outcome": "UNKNOWN"}
            for k in (
                "citation_location",
                "source_authority",
                "legal_version",
                "temporal_validity",
                "evidence_completeness",
            )
        },
    }
    report = {
        "schema_version": "verify-expanded-v1",
        "run_status": "COMPLETE",
        "overall_status": "UNVERIFIED",
        "claim_reports": [claim],
        "errors": [],
        "expanded_claim_reports": [{"claim_id": "C1", "status": "NOT_EVALUATED", "reason_code": "NO_ELIGIBLE_CONTEXT"}],
    }
    text = display_report(report)
    assert "Đã hoàn tất lượt kiểm tra" in text
    assert "đoạn nguồn viện dẫn hỗ trợ nội dung" in text
    assert "không có ngữ cảnh bổ sung đủ điều kiện" in text
    assert "thẩm quyền nguồn" in text


def test_compact_temporal_display_keeps_unknown_and_failures():
    from src.applications.tillegal.graphs.display import verification_summary

    dimensions = {
        k: {"outcome": "UNKNOWN"}
        for k in (
            "temporal_validity",
            "legal_version",
            "source_authority",
            "citation_location",
            "evidence_completeness",
        )
    }
    report = {
        "run_status": "COMPLETE",
        "binding": {"as_of_date": "2026-11-29"},
        "claim_reports": [{"content_supported": True, "verification_status": "UNVERIFIED", "dimensions": dimensions}],
        "base_report": {"expanded_claim_reports": [{"status": "NOT_EVALUATED"}]},
    }
    before = deepcopy(report)
    text = verification_summary(report, temporal_enabled=True)
    assert "hỗ trợ nội dung câu trả lời" in text
    assert "2026-11-29" in text and "hiệu lực" in text
    assert "NOT_EVALUATED" not in text and "C1/R1" not in text
    assert "chưa thực hiện đánh giá mở rộng" not in text
    assert report == before
    report["claim_reports"][0]["verification_status"] = "INVALID"
    assert "phát hiện lỗi" in verification_summary(report)
    report["run_status"] = "PARTIAL"
    assert "mới hoàn tất một phần" in verification_summary(report)


def test_temporal_toggle_changes_only_public_projection():
    from src.applications.tillegal.graphs.display import verification_summary

    dimensions = {
        k: {"outcome": "UNKNOWN"}
        for k in (
            "temporal_validity",
            "legal_version",
            "source_authority",
            "citation_location",
            "evidence_completeness",
        )
    }
    report = {
        "schema_version": "verify-temporal-v1",
        "run_status": "COMPLETE",
        "binding": {"as_of_date": "2026-12-07"},
        "claim_reports": [{"content_supported": True, "verification_status": "UNVERIFIED", "dimensions": dimensions}],
    }
    before = deepcopy(report)
    disabled = verification_summary(report, temporal_enabled=False)
    enabled = verification_summary(report, temporal_enabled=True)
    assert "hiệu lực" not in disabled and "hiệu lực" in enabled
    assert "phiên bản văn bản" not in disabled and "thẩm quyền nguồn" not in disabled
    assert "Chưa đủ dữ liệu xác nhận" not in disabled
    assert "hỗ trợ nội dung câu trả lời" in disabled
    assert report == before


def test_temporal_disabled_no_report_does_not_emit_temporal_warning():
    output = SimpleNamespace(
        summary_output={
            "answer_draft": "Nội dung nguồn.",
            "limitations": ["TEMPORAL_METADATA_INCOMPLETE"],
            "citations": [],
        },
        verification_report=None,
        judge_status="SUFFICIENT",
        recovery_info=None,
    )
    assert "hiệu lực" not in render_workflow_display(output, temporal_enabled=False)
    assert "hiệu lực" in render_workflow_display(output, temporal_enabled=True)
