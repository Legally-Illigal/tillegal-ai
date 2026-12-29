"""Tests for stage detail extraction from graph node deltas."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[3]))

from src.application.services.stage_details import build_stage_detail


def test_query_delta_lists_subqueries():
    detail = build_stage_detail(
        "query",
        {"plan": {"subqueries": [{"text": "Thời hạn bảo hộ nhiếp ảnh?"}, {"text": "Luật 2022 áp dụng?"}]}},
    )
    assert detail is not None
    assert detail["lines"][0] == "Tách thành 2 ý tra cứu"
    assert any("Thời hạn bảo hộ nhiếp ảnh?" in line for line in detail["lines"])


def test_query_delta_with_clarification():
    detail = build_stage_detail("query", {"clarification": "Bạn cần hỏi về loại quyền nào?"})
    assert detail is not None
    assert "làm rõ" in detail["lines"][0]


def test_search_delta_counts_evidence_per_response():
    from pydantic import BaseModel

    class Evidence(BaseModel):
        document_number: str = "36/2009/QH12"

    class Response(BaseModel):
        query: str = "thời hạn bảo hộ nhiếp ảnh"
        evidence: tuple = ()

    detail = build_stage_detail(
        "search",
        {"search_result": {"status": "COMPLETED", "responses": (Response(evidence=(Evidence(), Evidence())),)}},
    )
    assert detail is not None
    assert detail["lines"] == ["“thời hạn bảo hộ nhiếp ảnh” → 2 căn cứ (36/2009/QH12)"]


def test_search_delta_no_match():
    from pydantic import BaseModel

    class Response(BaseModel):
        query: str = "x"
        evidence: tuple = ()

    detail = build_stage_detail(
        "search", {"search_result": {"status": "COMPLETED", "responses": (Response(),)}}
    )
    assert detail is not None
    assert any("0 căn cứ" in line for line in detail["lines"])


def test_judge_sufficient_with_issue_labels():
    plan = {"issues": ["Thời hạn bảo hộ?", "Chuyển tiếp thế nào?"]}
    delta = {
        "judge_carrier": {
            "judge_result": {
                "status": "SUFFICIENT",
                "usable_evidence_ids": ["a", "b", "c"],
                "issue_checks": [
                    {"issue_id": "i1", "coverage": "full", "evidence_ids": ["a", "b"]},
                    {"issue_id": "i2", "coverage": "partial", "evidence_ids": ["c"]},
                ],
                "missing_items": ["văn bản sửa đổi trực tiếp"],
            }
        }
    }
    detail = build_stage_detail("judge", delta, plan=plan)
    assert detail is not None
    assert "đủ căn cứ" in detail["lines"][0]
    assert any("Ý 1 (Thời hạn bảo hộ?)" in line for line in detail["lines"])
    assert any("Còn thiếu" in line for line in detail["lines"])


def test_judge_insufficient():
    detail = build_stage_detail(
        "judge",
        {"judge_carrier": {"judge_result": {"status": "INSUFFICIENT", "issue_checks": [], "missing_items": []}}},
    )
    assert detail is not None
    assert "chưa đủ căn cứ" in detail["lines"][0]


def test_refine_new_query_and_no_new_query():
    detail = build_stage_detail("refine", {"decision": "search", "plan": {"subqueries": [{"text": "Điều 27 sửa đổi 2022"}]}})
    assert detail is not None
    assert any("Truy vấn mới" in line for line in detail["lines"])

    detail = build_stage_detail("refine", {"decision": "summary", "stop_reason": "no_new_query"})
    assert detail is not None
    assert any("Không tìm được truy vấn mới" in line for line in detail["lines"])


def test_verify_counts_claims():
    report = {
        "run_status": "COMPLETE",
        "claim_reports": [
            {"content_supported": True},
            {"content_supported": True},
            {"content_supported": False, "claim_text": "Hiệu lực từ 2010"},
        ],
    }
    detail = build_stage_detail("verify", {"verification_report": report})
    assert detail is not None
    assert "2 đoạn khớp" in detail["lines"][0]
    assert any("Chưa khớp" in line for line in detail["lines"])


def test_judge_retry_line():
    detail = build_stage_detail("judge_retry", {"judge_retries": 2})
    assert detail is not None
    assert "lần 2" in detail["lines"][0]


def test_unknown_node_without_signal_returns_none():
    assert build_stage_detail("finalize", {"output": {}}) is None
    assert build_stage_detail("accumulate", {"aggregate": {}}) is None
    assert build_stage_detail("verify_retry", {"nothing": 1}) is None


def test_lines_are_capped():
    plan = {"subqueries": [{"text": f"ý số {i} " + "dài " * 60} for i in range(8)]}
    detail = build_stage_detail("query", {"plan": plan})
    assert detail is not None
    assert len(detail["lines"]) <= 6
    assert all(len(line) <= 140 for line in detail["lines"])
